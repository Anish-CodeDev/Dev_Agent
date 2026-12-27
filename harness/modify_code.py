from google_api import get_google_client
#from dotenv import load_dotenv
#from google import genai
from google.genai import types
import json
from json import JSONDecoder
from mcp_client import call_tool
import asyncio
from grpc_utils.client import createFiles
from context import updateModifiedFlag
#load_dotenv()

def conv_from_str_to_dict(res):
    try:
        return json.loads(res)
    except json.JSONDecodeError:
            pass
    
    decoder = JSONDecoder()
    for i,ch in enumerate(res):
            if ch == '{':
                try:
                    obj, _ = decoder.raw_decode(res,i)
                    if isinstance(obj, dict):
                        return obj
    
                except json.JSONDecodeError:
                    continue
    return None
class ModifyCodeFunc:
    def __init__(self,request,app_name=None):
        self.request = request
        self.app_name = app_name
        self.prompt = f"""
        Which files in this codebase must be modified to fulfill the following instruction?

Instruction:
{self.request}

Identify only the files that need to change, based on the code you retrieve. Do not
write or suggest any code changes.

Answer in exactly this format, one entry per file:

FILES TO MODIFY:
- <relative/path/to/file.ext> | <symbol(s) affected> | <one-line reason> | confidence: high|medium|low

FILES TO CREATE:
- <relative/path/to/new_file.ext> | <one-line reason>

FILES TO REVIEW (possibly impacted, uncertain):
- <relative/path/to/file.ext> | <one-line reason>

ASSUMPTIONS:
- <any ambiguity in the instruction and how you interpreted it>

Rules:
- Only list a file under FILES TO MODIFY if it is supported by the code you retrieved.
- If you are unsure whether a file needs changing, put it under FILES TO REVIEW.
- Include tests, configs, type definitions, or migrations only if the instruction
  genuinely requires touching them.
- Use paths relative to the repository root.
- Do not paste code in the answer.
- If a section is empty, write "none".
        """
    async def fetch_relevant_nodes(self):
        if not self.app_name:

            res = await call_tool("answer_query",{"path":"/repos/dev_agent/","query":self.prompt,"deepThink":False,"rebuild":True})
        else:
            res = await call_tool("answer_query",{"path":f"/repos/{self.app_name}/","query":self.prompt,"deepThink":False,"rebuild":True})
        return conv_from_str_to_dict(res) if res else None
        
    def select_relevant_nodes(self,out):
        if not out:
            return None
        client = get_google_client()
        res = client.models.generate_content(
            model='gemini-3.1-flash-lite',
            contents=f"""
        You are a context selector for a code generation system. A retrieval pipeline has
        returned code blocks (nodes) from a codebase. Another model will later create or
        modify files to fulfill the instruction below. Your job is to choose which nodes
        that model needs as context, so it generates correct code. You do NOT write code.

        ## Instruction
        {self.prompt}

        ## Files to be created or modified
        {out['answer']}

        ## Candidate nodes
        {out['nodes']}

        ## Selection criteria
        KEEP a node if it:
        - is inside a file that will be modified, especially the exact code that will change
        or sits right around it
        - defines a function, class, type, interface, schema, or constant that the changed
        code calls, extends, implements, or must stay consistent with
        - shows a convention the new code should follow (naming, error handling, logging,
        patterns used by sibling code, an example of a similar feature)
        - contains callers or usages that could break because of the change
        - contains config, routes, or registrations the change must hook into

        DROP a node if it:
        - is unrelated to the instruction or to any file being created or modified
        - duplicates information already covered by another kept node
        - is boilerplate, comments-only, or an unused import block with no bearing on the change
        - only matches the instruction by keywords but has no relationship to the code being written

        ## Rules
        - Prefer a small, high-signal set over a large one. Include a node only if the
        model would generate worse code without it.
        - If a file will be modified, make sure at least the nodes covering the affected
        code in that file are kept, if any exist.
        - Judge only from the nodes provided. Do not invent node ids.
        - It is valid to select none if no node is useful.

        ## Output
        Return only JSON, with no extra text or markdown:
        {{"selected_node_ids": "id"}}
        """,
        config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0,
        ),
        )
        #res =  conv_from_str_to_dict(res.candidates[0].content.parts[0].text)
        res = conv_from_str_to_dict(res.text)
        if not res:
            return None
        res = res['selected_node_ids']
        nodes = [node for node in out['nodes'] if node['id'] in res]
        return nodes
    def generate_code(self,answer,rel_nodes):
        client = get_google_client()
        if not answer or not rel_nodes:
             return None
        res = client.models.generate_content(
            model='gemini-3.1-flash-lite',
            contents=f"""

                            You are a senior software engineer. Using the analysis below, write the complete
                code for every file that must be created or modified.

                ## Analysis (files to modify, create, and review, plus assumptions)
                {answer}

                ## Relevant code from the codebase
                {rel_nodes}

                ## Rules
                - Write each file in full, from top to bottom. Never use placeholders such as "..."
                or "rest of file unchanged".
                - For files under FILES TO MODIFY, preserve all existing code that does not need to
                change: imports, naming, formatting, and unrelated functions.
                - For files under FILES TO CREATE, write the file from scratch.
                - Files under FILES TO REVIEW are read-only context. Change them only if the
                instruction clearly requires it.
                - Follow the conventions visible in the provided code (naming, error handling,
                typing, structure). Use only symbols, imports, and APIs that appear in the
                provided code or the standard library. Do not invent any.
                - Keep signatures and behavior consistent with the callers and definitions shown.
                - Do not hand-edit generated files (e.g. *_pb2_grpc.py, *.pb.go). If a change is
                needed there, say so in "notes" instead.
                - Output only files that need to be created or changed, using the exact paths from
                the analysis.

                ## Output
                Return only JSON, with no extra text or markdown:
                {{
                "files": [
                    {{"path": "<relative/path>", "action": "create" | "modify", "content": "<complete file content>"}}
                ],
                "notes": "<assumptions or manual steps, e.g. regenerating protobuf code>"
                }}
                """,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0,
            ),
        )
        #res = conv_from_str_to_dict(res.candidates[0].content.parts[0].text)
        res = conv_from_str_to_dict(res.text)
        if not res:
            return None
        files = res['files']
        file_names = [file['path'] for file in files]
        contents = [file['content'] for file in files]
        createFiles(file_names,contents,self.app_name)
        updateModifiedFlag(self.app_name,True)
        return "Code has been generated and the codebase has been updated accordingly"
         
async def run_pipeline(request,app_name=None):
    obj = ModifyCodeFunc(request,app_name)
    res = await obj.fetch_relevant_nodes()
    rel_nodes = obj.select_relevant_nodes(res)
    res = obj.generate_code(res['answer'],rel_nodes)
    return res
if __name__ == "__main__":
    res = asyncio.run(run_pipeline("I would want a more efficient way of modifying code done by the agent"))
    print(res)