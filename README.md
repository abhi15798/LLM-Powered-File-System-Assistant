# LLM File Assistant

A resume file assistant. An LLM reads natural-language requests and calls Python file tools (read, list, write, search) to answer them.

## Project structure

```
.
├── fs_tools.py             # Part A: the four file system tools
├── llm_file_assistant.py   # Part B: LLM agent that calls the tools
├── test_fs_tools.py        # Manual test script for the tools (no LLM needed)
├── requirements.txt
├── README.md
└── resumes/                # 8 dummy resumes (PDF, DOCX, TXT)
```

## Setup

**Requirements:** Python 3.10+

```bash
pip install -r requirements.txt
```

Set an API key (OpenRouter or OpenAI). The assistant uses OpenRouter if `OPENROUTER_API_KEY` is set, otherwise OpenAI.

| | Windows PowerShell | macOS / Linux |
|---|---|---|
| OpenRouter | `$env:OPENROUTER_API_KEY="sk-or-..."` | `export OPENROUTER_API_KEY=sk-or-...` |
| OpenAI | `$env:OPENAI_API_KEY="sk-..."` | `export OPENAI_API_KEY=sk-...` |

Optional: choose a model with `LLM_MODEL`. Defaults are `openai/gpt-4o-mini` (OpenRouter) and `gpt-4o-mini` (OpenAI). The model must support tool/function calling.

Never commit your API key to the repository.

## Usage

### 1. Test the tools without an LLM

```bash
python test_fs_tools.py
```

This writes, lists, reads and searches a sample file in `test_resumes/`, and shows an error case.

### 2. Run the LLM assistant

```bash
python llm_file_assistant.py --root .
```

`--root` is the workspace folder. The assistant can only access files inside it. Lines starting with `[tool]` show each tool call the LLM makes.

Example queries:

```
Read all resumes in the resumes folder
Find resumes mentioning Python experience
Create a summary file for resume_john_doe.pdf
Which resumes mention Kubernetes?
How many resumes are in the PDF format?
```

Summaries are saved to `summaries/<resume_name>_summary.txt`. Type `exit` to quit.

## The tools (`fs_tools.py`)

| Function | Description | Returns |
|---|---|---|
| `read_file(filepath)` | Extracts text from PDF, TXT or DOCX | `dict`: `success`, `content`, `metadata` (filename, size, modified, word count, pages), `error` |
| `list_files(directory, extension=None)` | Lists files, optionally filtered by extension (`.pdf` or `pdf`) | `list` of dicts: `name`, `path`, `size_bytes`, `modified` |
| `write_file(filepath, content)` | Writes UTF-8 text, creates missing directories | `dict`: `success`, `bytes_written`, `created_directories`, `error` |
| `search_in_file(filepath, keyword)` | Case-insensitive search with surrounding context | `dict`: `total_matches`, `matches` (line, position, match, context), `error` |

Errors never raise exceptions. They are returned in the `error` field so the LLM can read them and recover.

## How the LLM integration works

1. Each tool has a JSON schema (name, description, parameters) sent to the LLM with every request.
2. The LLM replies with a `tool_calls` request instead of text, for example `read_file({"filepath": "resumes/a.pdf"})`.
3. The code runs the matching Python function and sends the result back as a `tool` message.
4. This repeats until the LLM answers in plain text.

Safety measures in `llm_file_assistant.py`:
- **Sandbox:** paths are resolved inside `--root`; paths like `../../etc/passwd` are rejected.
- **Output limit:** tool output is truncated at 12,000 characters.
- **Round limit:** at most 15 tool rounds per query.

## Limitations

- Scanned (image-only) PDFs return empty text with a warning, because OCR is not included.
- `search_in_file` is keyword-based: a resume saying "learning Python" also matches "Python experience". The LLM reads the context snippets to judge, but this is not guaranteed to be perfect.
- Models without tool-calling support (some free models) will answer without calling tools.
- `write_file` overwrites existing files without asking.

## Sample data

`resumes/` has 8 fictional resumes in mixed formats. They are designed for testing: some mention Python as real experience, one only says "learning Python" (`resume_neha_gupta.txt`), and two do not mention it at all.
