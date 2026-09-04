# Rule: Control of Plan Execution and Approval

## Strict Plan Approval Requirements
- **NO Automatic Execution:** The agent MUST NOT start executing any tasks or code changes in an implementation plan until explicit confirmation is provided by the user in the chat (e.g., "Proceed", "Дальше", "Согласен", "Выполняй").
- **Stop and Await Input:** Upon generating or updating an `implementation_plan.md` artifact, the agent MUST immediately stop and yield control to the user without calling further execution tools.
- **Clarification First:** If any part of the plan is ambiguous or has open questions, resolve them with the user before proceeding to implementation.
