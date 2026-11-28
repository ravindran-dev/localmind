# JARVIS permissions and authentication

JARVIS uses two separate steps for privileged actions: LocalMind first shows what an agent wants to do, then Linux authenticates the approved operation.

## How it is wired

### Package installation from the desktop app

1. The JARVIS chat recognizes `install <package> using archon` and sends the request to the typed `package.install` tool.
2. The Archon Package Manager resolves the package and returns its plan, exact command, and plan hash. It does not install anything at this point.
3. LocalMind shows the branded **Review package permission** dialog with the owning agent, package, plan, and exact command.
4. **Approve once** invokes the same `package.install` tool with the reviewed hash. The backend resolves the plan again and rejects it if it changed.
5. The backend launches the fixed `pkexec` Archon command. Linux PolicyKit provides its authentication UI; JARVIS never receives or stores the password.

The main code paths are `src/views/JarvisHome.tsx`, `src/components/ui/Dialog.tsx`, `backend/jarvis/tools.py`, and `backend/jarvis/package_actions.py`.

### Root commands from the terminal

Direct system actions entered as `@jarvis <request>` route to the command agent, which proposes one command. LocalMind displays the requesting agent, exact command, and working directory and asks for confirmation before running the command through `sudo`. `@jarvis run ...` also runs its exact argv through `sudo`; no `--root` switch is needed. `sudo` uses the system's normal authentication timeout and asks for a password when required. LocalMind does not read or save it. The password prompt is owned by Linux `sudo`, so LocalMind cannot restyle it as a branded popup. The LocalMind backend, chat, memory, and read-only inspection stay under the normal user account.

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
