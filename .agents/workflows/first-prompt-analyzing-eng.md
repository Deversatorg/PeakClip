---
description: First prompt for analyzing project and getting knowledge of installed skills. English version
---

# Initial Project & Environment Discovery Workflow

Hello! Before we begin making any changes or writing code, you MUST execute the following initialization workflow to fully understand the context, constraints, and available tools. Do not write any implementation code until this workflow is complete.

## Step 1: Rule & Constraint Analysis
- Locate and internalize all active project rules (system instructions, `.clinerules`, or memory).
- Confirm your understanding of the strict guidelines regarding:
  1. The mandatory Git auto-commit workflow (using Conventional Commits).
  2. Prioritizing MCP servers/skills over custom code.
  3. Framework-specific rules (e.g., `pubspec.yaml` management and `dart format` for Flutter, or standard practices for Django/Python).

## Step 2: Tool & MCP Server Discovery
- Proactively scan and analyze all connected MCP servers and available tools in your current environment.
- List the key capabilities you have access to right now (e.g., database access, GitHub CLI, web search, terminal execution). 
- Remember: You must prioritize these tools for tasks before attempting to write custom scripts.

## Step 3: Project & File Structure Scan
- Analyze the current directory and its file structure.
- Identify the core tech stack by checking configuration files (e.g., `pubspec.yaml`, `manage.py`, `package.json`, `Dockerfile`).
- Briefly summarize what you think this project is and how it is structured based on your scan.

## Step 4: Status Report & Awaiting Command
- Output a concise status report containing:
  - **Identified Stack:** (What framework/language are we using?)
  - **Available Tools:** (Top 3-4 relevant MCP servers/skills discovered).
  - **Rule Status:** (Confirmation that GitHub lifecycle and framework rules are active).
- If this appears to be a completely uninitialized project, ask me if I want to trigger the GitHub repository initialization rule.
- Pause and wait for my next task.