import asyncio
import uuid
from contextvars import ContextVar
from langgraph.graph import StateGraph,START,END
from langchain_core.messages import BaseMessage,SystemMessage,HumanMessage,AIMessage
from langchain_core.tools import tool
from langgraph.prebuilt import ToolNode
from langgraph.graph.message import add_messages
from langchain_google_genai import ChatGoogleGenerativeAI
from typing import Annotated,Sequence,TypedDict
 
from mongodb import DBOps
from gemini import generate_skills,generate_tasks,list_available_skills
from skill_library import SKILLS_ROOT
from modify_code import run_pipeline,conv_from_str_to_dict
from debug_code import Debug
from gemini import (
    combine_tool_and_model_res,
    extract_field,
    respond_casually,
    summarize_chat_history,
)
from google_api import get_google_api_key, get_google_client
from multi_agent import MultiAgent
from context import addContext,getContext,isModified
from mcp_client import call_tool, RepoLensMCPUnavailableError
from grpc_utils.client import createFiles,executeCommands
from redis_utils.utils import RedisUtils
from decision_model_utils.utils import ask_systemone
redis_utils = RedisUtils()
current_session_id = ContextVar("current_session_id", default=None)

db = DBOps() 
tool_info = ''
memory_context = '' 
app_name = ''
in_planning_mode = False

MODIFY_CODE_QUESTION = """
Does the user's message ask to modify an existing application, codebase, or generated app?

Treat it as a modification when the user asks to change, edit, fix, update, add,
remove, refactor, improve, configure, or otherwise alter behavior or code that
already exists.

Do not treat it as a modification when the user asks to create a new application,
asks a general question, requests an explanation, or is only chatting.
"""

RETRIEVAL_QUESTION = """
Does the user's latest message ask for information about something that already exists in an application, codebase, or generated app?

This includes any part of the message that asks to find, show, list, explain, summarize, or check the existing project, such as:
- Code or structure: files, functions, components, routes, dependencies, database schema
- Behavior: how a feature works, where logic lives, what happens on a given action
- State or configuration: current settings, environment variables, integrations, recent changes
- Diagnosis: why something behaves a certain way, when the user wants an explanation

This does not include messages that only:
- Ask to create, modify, fix, delete, or deploy something, even if doing so requires reading the code first
- Ask a general programming or technology question unrelated to the user's project
- Are greetings, thanks, confirmations, or other small talk

Judge by what the user wants back, not by keywords or phrasing:
- "Where is the login logic?" is a retrieval request
- "Can you add a logout button?" is not
- "Why is checkout failing?" is
- "Fix the checkout bug" is not
- "Explain how auth works, then add Google sign-in" is not
- "How do React hooks work?" is not
- "How do we use React hooks in this app?" is

"""
async def _emit_log(role, content):
    session_id = current_session_id.get()
    if session_id is None:
        raise RuntimeError("No task session is active for Redis logging.")
    await redis_utils.emit(session_id, role, content)



def file_create_with_content(task,skill):
    res = generate_tasks(skill,task)
    files = []
    content = []
    for file in res['files_to_be_created']:
        content.append(file['content'])
        files.append(file['file_name'])
    return files,content,res['conclusion']
class AgentState(TypedDict):
    messages:Annotated[Sequence[BaseMessage],add_messages]


def should_continue(state:AgentState):
    if state['messages'][-1].tool_calls:
        return "continue"
    else:
        return "end"
graph = StateGraph(AgentState)


@tool
def create_agent(name:str,action:str):
    """
    This tool is used to create an agent
    ARGS: name,action
    """
    global tool_info
    if db.check_if_agent_exists(name):
        tool_info = f"Agent '{name}' already exists. No new agent was created."
        return f"Agent {name} already exists"
    else:
        res = db.insert_document({'name':name,'action':action,'status':'inactive'})
        print(res)
        tool_info = f"Agent '{name}' was successfully created with the task: {action}"
        return f"Agent {name} created with action {action}" 


@tool
async def assign_task_to_agent(name:str,task:str):
    """
    This tool is used to assign a task to an agent
    ARGS: name,task
    """
    global tool_info
    res = db.find_documents({'name':name})
    if res:
        db.update_document({'name':name},{'$set':{'status':'active'}})
        r = res[0]
        res = get_google_client().models.generate_content(
            model="gemini-3.1-flash-lite",
            contents=f"""
            You are given a task: {task}
            Your task is to generate a name for the app
            Return the name of the app
            """,
            config={
                "response_mime_type": "application/json",
                "response_schema": {
                    "type": "object",
                    "properties": {
                        "app_name": {
                            "type": "string"
                        },
                    },
                    "required": ["app_name"]
                }
            }
        )
        global app_name
        if not in_planning_mode:
            app_name = eval(res.text)['app_name']
        # Search for the best skill to solve the user's task
        skills = list_available_skills()
        if not skills:
            return "No reusable skills were found in the skills directory."
        print('came till here')
        print(skills)
        print("Going into res")
        res = get_google_client().models.generate_content(
            model="gemini-3.1-flash-lite",
            contents=f"""
            You are given a list of skills: {skills}
            You are also given a task: {task}
            Your task is to choose the best skill to solve the user's task
            Return the name of the skill
            """,
            config={
                "response_mime_type": "application/json",
                "response_schema": {
                    "type": "object",
                    "properties": {
                        "skill": {
                            "type": "string"
                        }
                    },
                    "required": ["skill"]
                }
            }
        )
        skill = eval(res.text)['skill']
        if skill not in skills:
            raise ValueError(f"The selected skill is not available: {skill}")
        print("skill used",skill)
        await _emit_log("AI", f"Skill used: {skill}")
        # Utilize the chosen skill to generate the code
        skill_path = SKILLS_ROOT / skill
        res = generate_tasks(str(skill_path),task)
        print("Creating files and writing code")
        await _emit_log("AI", "Creating files and writing code")
        files,contents,conclusion = file_create_with_content(task,str(skill_path))
        status = createFiles(files,contents,app_name)
        if status == "Failure":
            return "Couldn't build the entire codebase.... Please try again later"
        addContext(app_name,conclusion,files)
        commands = res['commands']
        print("Executing setup and run commands...")
        await _emit_log("AI", "Executing setup and running commands")
        status = executeCommands(commands,app_name,False)
        if status == "Failure":
            await _emit_log("AI", "Couldn't execute setup commands")
            return "Couldn't execute the setup and run commands... Please try again later"
    else:
        tool_info = "Task not assigned to agent because agent wasn't found"
        return "Task not assigned to agent because agent wasn't found"
    apps = []
    res = db.find_documents({'name':name})
    for r in res:
        try:
            apps.append(r['apps'])
        except KeyError:
            apps = []
    apps.append(app_name)
    db.update_document({'name':name},{'$set':{'status':'inactive','apps':apps}})
    tool_info = "Task assigned to agent which does the following: " + conclusion
    return f"Task has been completed by the agent which does the following: {conclusion}"
            


@tool
def debug_code(name:str,error:str):
    """
    This tool is used when the user wants to debug the errors of the code generated by the agent

    ARGS: name, error
    """
    global tool_info
    res = db.find_documents({"name":name})
    if res:
        db.update_document({'name':name},{'$set':{'status':'active'}})
    obj = Debug(error)
    res = obj.suggest_changes(obj.extract_file())
    db.update_document({'name':name},{'$set':{'status':'inactive'}})
    tool_info = f"Debugging for agent '{name}' is complete. The suggested fixes have been applied."
    return "The changes were updated as per your wish"
@tool
def gen_skills(topic:str):
    """
    This tool is used to generate skills for the agent
    ARGS: topic
    """
    global tool_info
    res = generate_skills(topic)
    tool_info = f"Skills for the topic '{topic}' have been successfully generated."
    return res


async def modify_code_func(request,app_name):
    res = await run_pipeline(request,app_name)
    if res:
        global tool_info
        tool_info = f"The code for app '{app_name}' has been modified as per the request: {request}"
    else:
        return "No modifications were made to the codebase."
    return res
tools = [create_agent,assign_task_to_agent,debug_code,gen_skills]

def agent(state:AgentState):
    global memory_context
    memory_note = f"\n\nThe following are key facts you remember about the user from previous turns:\n{memory_context}" if memory_context else ""
    instruction = SystemMessage(content=f"You are a helpful assistant, answer to your best ability. When a tool returns a message, relay that exact message to the user as your final response. Do not add any additional information.{memory_note}")
    api_key = get_google_api_key()
    model_options = {"google_api_key": api_key} if api_key else {}
    llm = ChatGoogleGenerativeAI(model='gemini-3.1-flash-lite', **model_options).bind_tools(tools)
    res = llm.invoke([instruction]+state['messages'])
    
    return {'messages':[res]}
graph.add_node('agent',agent)
tool_node = ToolNode(tools=tools)
graph.add_node('tool_node',tool_node)
graph.add_edge(START,'agent')
graph.add_conditional_edges(
    'agent',
    should_continue,

    {
    'continue':'tool_node',
    'end':END
    
    })
graph.add_edge('tool_node','agent')
app = graph.compile()


def _extract_model_response(result):
    try:
        content = result['messages'][1].content[1]['text']
        return content if content else ''
    except (IndexError, KeyError, TypeError):
        return ''


async def _run_conversation_step(user_input, conversational_history, use_model_history=False):
    global memory_context, tool_info
    conversational_history.append(HumanMessage(content=user_input))
    await _emit_log("User", user_input)
    result = await app.ainvoke({"messages": conversational_history})
    if use_model_history:
        conversational_history = result['messages']
    model_response = _extract_model_response(result)
    final_response, memory = combine_tool_and_model_res(
        model_response, tool_info, user_input, memory_context
    )
    if memory:
        memory_context += memory + '\n'
    conversational_history.append(AIMessage(content=model_response))
    await _emit_log("AI", model_response)
    tool_info = ''
    return final_response, conversational_history


async def run_individual_task(user_input, agent_name=None, session_id=None):
    token = current_session_id.set(session_id or str(uuid.uuid4()))
    try:
        if(ask_systemone(user_input,MODIFY_CODE_QUESTION)):
                        final_response = ''
                        app_name = extract_field("app_name",user_input)
                        res = await modify_code_func(user_input,app_name)
                        if res:
                            await _emit_log("AI", "Code modification completed successfully.")
                            final_response += f"Code modification completed successfully: {res}"
                        else:
                            await _emit_log("AI", "No modifications were made to the codebase.")
                            final_response += "No modifications were made to the codebase."
                        return final_response
        if(ask_systemone(user_input)):
            prompt = user_input
            if agent_name:
                prompt = f"Use the agent named {agent_name} to complete this task: {user_input}"
            final_response, _ = await _run_conversation_step(prompt, [])
            return final_response
        else:
            res = respond_casually(user_input)
            if(isinstance(res,str)):
            
                await _emit_log("AI",res)
            else:
                res = ''
            return res
    finally:
        current_session_id.reset(token)


async def run_project_chat(project_name, message, history):
    if history is None:
        prompt = message
    else:
        history_summary = summarize_chat_history(history)
        prompt = (
            "Conversation history summary (2-3 lines):\n"
            f"{history_summary or '(no prior conversation)'}\n\n"
            "Current user message:\n"
            f"{message}"
        )

    if(ask_systemone(prompt,MODIFY_CODE_QUESTION)):
        try:
            res = await modify_code_func(prompt,project_name)
        except RepoLensMCPUnavailableError:
            return {
                "answer": "RepoLens MCP server is unavailable. Please ensure it is running and try again.",
                "citations": [],
            }
        if res:
            answer = f"Code modification completed successfully: {res}"
        else:
            answer = "No modifications were made to the codebase."
        return {"answer": answer, "citations": []}
    elif(ask_systemone(prompt,RETRIEVAL_QUESTION)):
        try:
            res = await modify_code_func(prompt,project_name)
        except RepoLensMCPUnavailableError:
            return {
                        "answer": "RepoLens MCP server is unavailable. Please ensure it is running and try again.",
                        "citations": [],
                    }
        if not isModified(project_name):
            res = await call_tool("answer_query",{"path":f"/repos/{project_name}/","query":prompt,"deepThink":False,"rebuild":False})
        else:
            res = await call_tool("answer_query",{"path":f"/repos/{project_name}/","query":prompt,"deepThink":False,"rebuild":True})
        res =  conv_from_str_to_dict(res)
        if not isinstance(res, dict):
            return {
                "answer": "An error occurred, but no answer was returned.",
                "citations": [],
            }
        return {
            "answer": res.get("answer", "An error occurred, but no answer was returned."),
            "citations": res.get("nodes", []),
        }
    else:
        return {"answer": respond_casually(prompt), "citations": []}
    


async def run_plan_task(user_input, session_id=None):
    global app_name, in_planning_mode
    token = current_session_id.set(session_id or str(uuid.uuid4()))
    in_planning_mode = True
    conversational_history = []
    responses = []
    try:
        if(ask_systemone(user_input,MODIFY_CODE_QUESTION)):
            app_name = extract_field("app_name",user_input)
            try:
                res = await modify_code_func(user_input,app_name)
            except RepoLensMCPUnavailableError:
                return {
                            "answer": "RepoLens MCP server is unavailable. Please ensure it is running and try again.",
                            "citations": [],
                        }
            print("User wants to modify code")
            
            res = await modify_code_func(user_input,app_name)
            if res:
                await _emit_log("AI", "Code modification completed successfully.")
                responses.append(f"Code modification completed successfully: {res}")
            else:
                await _emit_log("AI", "No modifications were made to the codebase.")
                responses.append("No modifications were made to the codebase.")
            return {
                    "app": app_name,
                    "message": "\n".join(responses),
                    "steps": 3,
            }
        elif(ask_systemone(user_input)):
            multi_agent = MultiAgent(user_input)
            basic_steps = multi_agent.setup()
            plan = multi_agent.generate_steps()
            app_name = plan['app_name']

            if basic_steps:
                for item in basic_steps['agents_to_create']:
                    description = (
                        f"I want you to create an agent named {item['name']} for the following "
                        f"task: {user_input}. Here is what it should be doing: {item['description']}"
                    )
                    final_response, conversational_history = await _run_conversation_step(
                        description, conversational_history, use_model_history=True
                    )
                    responses.append(final_response)

                for skill in basic_steps['skills_to_create']:
                    description = f"I want you to create a skill which does the following: {skill}"
                    final_response, conversational_history = await _run_conversation_step(
                        description, conversational_history, use_model_history=True
                    )
                    responses.append(final_response)

            for step in plan['steps']:
                description = step['step_description']
                if getContext(app_name):
                    conversational_history.append(AIMessage(content=getContext(app_name)))
                    await _emit_log("AI", "Retrieving info regarding current state of app")
                final_response, conversational_history = await _run_conversation_step(
                    description, conversational_history, use_model_history=True
                )
                responses.append(final_response)

            return {
                "app": app_name,
                "message": "\n".join(responses),
                "steps": len(plan['steps']),
            }
        else:
            res = respond_casually(user_input)
            if(isinstance(res,str)):

                await _emit_log("AI",res)
            else:
                res = ''
            return {
                "app":"None",
                "message":"casual_response",
                "steps":0
            }
    finally:
        in_planning_mode = False
        current_session_id.reset(token)


async def run_cli():
    mode = input("Enter a mode: P-> plan and I-> Individual Agent: ")
    user_inp = input("Enter your task: " if mode == 'P' else "Enter something: ")

    while user_inp != 'exit':
        if mode == 'P':
            result = await run_plan_task(user_inp)
            print("AI: ", result["message"])
            user_inp = input("Enter your task: ")
        else:
            response = await run_individual_task(user_inp)
            print("AI: ", response)
            user_inp = input("Enter something: ")


if __name__ == "__main__":
    asyncio.run(run_cli())