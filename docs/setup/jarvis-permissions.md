# JARVIS permissions and authentication

For each privileged action, JARVIS first shows the operation for approval. Linux then authorizes it using the account’s existing `sudo` or PolicyKit policy.

## How it is wired

### Reviewed package installation on Arch

1. JARVIS chat routes `install <package>` to the typed `package.install` tool.
2. The Archon Package Manager resolves the package and returns the plan, exact command, and a single-use review token that expires after ten minutes.
3. LocalMind shows the branded **Review package permission** dialog with the owning agent, package, plan, and exact command.
4. **Approve once** invokes the same `package.install` tool with the review token. The backend resolves the plan again and verifies both the plan and the exact command before executing.
5. The backend launches the fixed `pkexec` Archon command. Linux PolicyKit handles authentication.

Desktop approval requires administrator-controlled Archon and `pkexec` executables in system bin directories and a plan that identifies the requested official packages. AUR plans and Archon installations under `~/.local/bin` or `~/.cargo/bin` use `/install <package>` in JARVIS or `@jarvis install <package>` in a shell. Archon presents the live plan and handles its own confirmation as your user. Desktop chat can preview these plans and show the terminal command.

The main code paths are `src/views/JarvisHome.tsx`, `src/components/ui/Dialog.tsx`, `backend/jarvis/tools.py`, and `backend/jarvis/package_actions.py`.

### Package review on Nizho

Use `/install <Flatpak app ID>` in JARVIS. Archon shows the resolved plan and
keeps its original D-Bus connection open while you approve, so the Nizho service
can verify the caller and plan before authorizing through PolicyKit. Desktop
chat provides a preview and the corresponding terminal command. Use `/archon status`
to check what the host supports.

### Root commands from the terminal

Direct system actions entered as `@jarvis <request>` route to the command agent, which proposes one command. `@jarvis run COMMAND [ARG ...]` and the TUI’s `/run COMMAND` let you supply the exact command yourself. Both show the command and working directory and wait for a Yes/No decision. Linux `sudo` owns any password prompt. Chat, memory, and read-only inspection run under the normal user account. Approved privileged command output stays in the current terminal, while conversation history stores the program name and exit status.

The HTTP API accepts loopback peers and checks the host and allowed browser origins. Local programs with access to the loopback port can still call the API. Keep the API private on the machine.

## Manual checks

### Preview the desktop permission dialog without installing

1. Start the LocalMind backend and desktop app.
2. On Arch with a system-installed Archon, ask JARVIS to install a missing official package by its exact name.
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
