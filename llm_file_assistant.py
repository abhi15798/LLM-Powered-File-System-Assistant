"""
llm_file_assistant.py - LLM agent that calls fs_tools based on user queries (OpenAI).

Flow:
    user query -> LLM -> (tool_calls) -> we run the Python function
               -> (role="tool" message) -> LLM -> ... -> final text answer

Setup:
    pip install openai pypdf python-docx
    Windows PowerShell:  $env:OPENROUTER_API_KEY="your_key"   (or OPENAI_API_KEY)
    Mac/Linux:           export OPENROUTER_API_KEY=your_key
    Optional model:      $env:LLM_MODEL="openai/gpt-4o-mini"

Run:
    python3 llm_file_assistant.py
    python3 llm_file_assistant.py --root .
"""

import argparse
import json
import os
from pathlib import Path

from openai import OpenAI, OpenAIError

from fs_tools import list_files, read_file, search_in_file, write_file

OPENROUTER_URL = "https://openrouter.ai/api/v1"
USE_OPENROUTER = bool(os.getenv("OPENROUTER_API_KEY"))
# OpenRouter model ids look like "provider/model". Override with LLM_MODEL.
MODEL = os.getenv("LLM_MODEL") or (
    "openai/gpt-4o-mini" if USE_OPENROUTER else "gpt-4o-mini"
)


def make_client() -> OpenAI:
    """OpenRouter speaks the OpenAI API format, so only base_url and key change."""
    if USE_OPENROUTER:
        return OpenAI(base_url=OPENROUTER_URL, api_key=os.environ["OPENROUTER_API_KEY"])
    return OpenAI()  # reads OPENAI_API_KEY from environment
MAX_TOOL_ROUNDS = 15  # safety cap so the agent can't loop forever
MAX_RESULT_CHARS = 12_000  # keep huge resumes from flooding the context

SYSTEM_PROMPT = """You are a file assistant for resume processing. Use the tools \
to answer; never guess file contents.

Guidelines:
- To work with "all resumes in a folder": call list_files first, then read_file \
on each file.
- To find resumes mentioning a skill: list_files, then search_in_file on each \
resume. Report which files matched and the context snippets. Also report files \
that could not be read.
- To create a summary file: read_file the resume, write the summary yourself, \
then save it with write_file (default: summaries/<resume_name>_summary.txt). \
Tell the user the path.
- Paths are relative to the workspace root. Be concise."""


# --------------------------------------------------------------------------- #
# Tool schemas (what the LLM sees) - OpenAI format
# --------------------------------------------------------------------------- #
def _tool(name: str, description: str, properties: dict, required: list) -> dict:
    """Wrap a JSON Schema in OpenAI's {"type": "function", "function": {...}}."""
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {  # same JSON Schema as Anthropic's input_schema
                "type": "object",
                "properties": properties,
                "required": required,
            },
        },
    }


TOOLS = [
    _tool(
        "read_file",
        "Read a resume file (.pdf, .txt, .docx) and return its extracted text "
        "plus metadata (size, word count, pages, etc.).",
        {"filepath": {"type": "string", "description": "Path to the file"}},
        ["filepath"],
    ),
    _tool(
        "list_files",
        "List files in a directory with name, size and modified date. "
        "Optionally filter by extension.",
        {
            "directory": {"type": "string", "description": "Directory path"},
            "extension": {
                "type": "string",
                "description": "Optional filter, e.g. '.pdf' or 'txt'",
            },
        },
        ["directory"],
    ),
    _tool(
        "write_file",
        "Write text content to a file. Creates parent directories if needed. "
        "Overwrites existing files.",
        {
            "filepath": {"type": "string", "description": "Destination path"},
            "content": {"type": "string", "description": "Text to write"},
        },
        ["filepath", "content"],
    ),
    _tool(
        "search_in_file",
        "Case-insensitive keyword search inside a file. Returns matches with "
        "surrounding context.",
        {
            "filepath": {"type": "string", "description": "File to search"},
            "keyword": {"type": "string", "description": "Text to look for"},
        },
        ["filepath", "keyword"],
    ),
]

TOOL_FUNCTIONS = {
    "read_file": read_file,
    "list_files": list_files,
    "write_file": write_file,
    "search_in_file": search_in_file,
}


# --------------------------------------------------------------------------- #
# Assistant
# --------------------------------------------------------------------------- #
class FileAssistant:
    def __init__(self, root: str = ".", client=None, model: str = MODEL, verbose=True):
        self.root = Path(root).expanduser().resolve()
        self.client = client or make_client()
        self.model = model
        self.verbose = verbose
        # OpenAI takes the system prompt as the first message
        self.messages = [{"role": "system", "content": SYSTEM_PROMPT}]

    # -- sandboxing: LLM can only touch files inside self.root ---------------- #
    def _resolve(self, raw_path: str) -> str:
        path = (self.root / raw_path).resolve()
        if path != self.root and self.root not in path.parents:
            raise PermissionError(f"Access outside workspace is not allowed: {raw_path}")
        return str(path)

    def _run_tool(self, name: str, raw_arguments: str) -> str:
        """Execute one tool call. Always returns a JSON string (errors included)."""
        func = TOOL_FUNCTIONS.get(name)
        if func is None:
            return json.dumps({"error": f"Unknown tool: {name}"})

        try:
            # OpenAI sends arguments as a JSON *string*, so we must parse it
            args = json.loads(raw_arguments or "{}")
            if "filepath" in args:
                args["filepath"] = self._resolve(args["filepath"])
            if "directory" in args:
                args["directory"] = self._resolve(args["directory"])

            result = func(**args)
            text = json.dumps(result, default=str)
            if len(text) > MAX_RESULT_CHARS:
                if isinstance(result, dict) and "content" in result:
                    result["content"] = result["content"][:MAX_RESULT_CHARS]
                    result["truncated"] = True
                    text = json.dumps(result, default=str)
                else:
                    text = text[:MAX_RESULT_CHARS] + " ...[truncated]"
            return text
        except Exception as exc:  # bad JSON, bad args, sandbox violation, etc.
            return json.dumps({"error": f"{type(exc).__name__}: {exc}"})

    def chat(self, user_message: str) -> str:
        """Send a query; run the tool-calling loop until the LLM gives a final answer."""
        self.messages.append({"role": "user", "content": user_message})

        for _ in range(MAX_TOOL_ROUNDS):
            response = self.client.chat.completions.create(
                model=self.model,
                messages=self.messages,
                tools=TOOLS,
            )
            message = response.choices[0].message

            # No tool calls -> this is the final answer
            if not message.tool_calls:
                self.messages.append({"role": "assistant", "content": message.content})
                return message.content or ""

            # Save the assistant's tool-call request in history (required by the API)
            self.messages.append(
                {
                    "role": "assistant",
                    "content": message.content,
                    "tool_calls": [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {
                                "name": tc.function.name,
                                "arguments": tc.function.arguments,
                            },
                        }
                        for tc in message.tool_calls
                    ],
                }
            )

            # One response can contain several tool calls; answer every one of them
            for tc in message.tool_calls:
                if self.verbose:
                    print(f"  [tool] {tc.function.name}({tc.function.arguments})")
                output = self._run_tool(tc.function.name, tc.function.arguments)
                self.messages.append(
                    {"role": "tool", "tool_call_id": tc.id, "content": output}
                )

        return "Stopped: too many tool-call rounds. Try a more specific request."


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def main():
    parser = argparse.ArgumentParser(description="LLM-powered resume file assistant")
    parser.add_argument("--root", default=".", help="Workspace root (default: cwd)")
    args = parser.parse_args()

    assistant = FileAssistant(root=args.root)
    print(f"File assistant ready. Workspace: {assistant.root}  Model: {assistant.model}")
    print("Try: 'Read all resumes in the resumes folder'  |  type 'exit' to quit\n")

    while True:
        try:
            query = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if query.lower() in {"exit", "quit"}:
            break
        if not query:
            continue
        try:
            print(f"\nAssistant: {assistant.chat(query)}\n")
        except OpenAIError as exc:
            print(f"\nAPI error: {exc}\n")


if __name__ == "__main__":
    main()
