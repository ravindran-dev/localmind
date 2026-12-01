# JARVIS permissions and authentication

For each privileged action, JARVIS first shows the operation for approval. Linux then authorizes it using the account’s existing `sudo` or PolicyKit policy.

## How it is wired

### Package installation from the desktop app

1. The JARVIS chat recognizes `install <package> using archon` and sends the request to the typed `package.install` tool.
2. The Archon Package Manager resolves the package and returns the plan, exact command, and a single-use review token that expires after ten minutes.
3. LocalMind shows the branded **Review package permission** dialog with the owning agent, package, plan, and exact command.
4. **Approve once** invokes the same `package.install` tool with the review token. The backend resolves the plan again and verifies both the plan and the exact command before executing.
5. The backend launches the fixed `pkexec` Archon command. Linux PolicyKit handles authentication.

This workflow requires administrator-controlled Archon and `pkexec` executables in system bin directories. A user-owned Archon installation is unavailable to this workflow.

The main code paths are `src/views/JarvisHome.tsx`, `src/components/ui/Dialog.tsx`, `backend/jarvis/tools.py`, and `backend/jarvis/package_actions.py`.

### Root commands from the terminal

Direct system actions entered as `@jarvis <request>` route to the command agent, which proposes one command. `@jarvis run COMMAND [ARG ...]` and the TUI’s `/run COMMAND` let you supply the exact command yourself. Both show the command and working directory and wait for a Yes/No decision. Linux `sudo` owns any password prompt. Chat, memory, and read-only inspection run under the normal user account. Approved privileged command output stays in the current terminal, while conversation history stores the program name and exit status.

The HTTP API accepts loopback peers and checks the host and allowed browser origins. Local programs with access to the loopback port can still call the API. Keep the API private on the machine.

## Manual checks

### Preview the desktop permission dialog without installing

1. Start the LocalMind backend and desktop app.
2. In JARVIS chat, send `install spotify using archon`.
3. Review the Archon plan and command in the LocalMind dialog.
4. Choose **Cancel**. No install or authentication should start.

To check that PolicyKit appears, click **Approve once**, then cancel the Linux authentication prompt. The package must not install.

### Check the root approval flow

In a terminal, run:

```sh
@jarvis run id -u
```

Review the command in the LocalMind panel. Enter your password only if `sudo` asks. The harmless command prints `0` if the elevated operation succeeds.

These flows are separate: the desktop modal approves package installation; the terminal panel approves root commands. The desktop app does not currently provide a general-purpose root command runner.
