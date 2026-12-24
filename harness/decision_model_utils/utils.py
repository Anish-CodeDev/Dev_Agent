import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from google_api import get_google_api_key
from google import genai

'''
from dotenv import load_dotenv
load_dotenv()
'''

def ask_systemone(state,question=None):
    low = 0.3
    if not question:
        question = ("Does this message ask the assistant to perform a task such as "
        "searching, creating, analyzing, running something, or multi-step work?")

    client = genai.Client(api_key=get_google_api_key(), http_options={"api_version": "v1beta"})
    res = client.decisions.create(
        model='gemini-decision-2',
        input=state,
        questions={
             "is_task":{
                 "type":"noul",
                 "instructions":question
            }
        }
    )
    r = res.answers['is_task']
    p = r.noul
    print(f"Score: {p:.2f}, Confidence: {r.confidence:.2f}")
    return p>low

if __name__ == "__main__":
    print(ask_systemone("hey there"))
    MODIFY_CODE_QUESTION = """
        Does the user's message ask to modify an existing application, codebase, or generated app?

        Treat it as a modification when the user asks to change, edit, fix, update, add,
        remove, refactor, improve, configure, or otherwise alter behavior or code that
        already exists.

        Do not treat it as a modification when the user asks to create a new application,
        asks a general question, requests an explanation, or is only chatting.
        """
    #print(ask_systemone("I would like to enhance the app named website so that it focusses more on agentic ai",MODIFY_CODE_QUESTION))
    print(ask_systemone("I want you to create a new app which focuses on agentic ai",MODIFY_CODE_QUESTION))
