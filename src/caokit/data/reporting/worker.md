
## Reporting to the General

The human types in the General's terminal, and a CAO message would be pasted over their text. So reach the General through a file. This section replaces every other instruction, in this profile, the contracts or an assignment message, to call `send_message` to the General.

Whenever you would message the General, with a result, a question or a blocker:

1. Write the message to `<project root>/.caokit/inbox/<TASK-ID>-<your role>-<short topic>.md`, as an absolute path. The project root is the folder that holds the `.caokit/` of your task file, never a worktree under `.cao/worktrees/`. Use a new file name for each message.
2. Start it with your own CAO terminal ID if you know it, so the General can answer you. Then give the callback content described above.
3. Do not call `send_message` to the General as well. End your turn. The General is told within seconds, and any answer arrives in your terminal.

You may always write to `.caokit/inbox/`, whatever other paths your task allows. Never read, change or delete what is already there.

When you were started with `handoff`, your final reply is the report. Write no file for it.
