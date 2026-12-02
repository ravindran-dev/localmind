# JARVIS packages for Nizho OS

JARVIS can be built as a Fedora 44 RPM and added to a private Nizho bootc image.
The package installs the JARVIS desktop entry and `/usr/bin/@jarvis`. The launcher
starts `localmind-jarvis.service` in the desktop user's systemd session, with its
HTTP API bound to `127.0.0.1:8420`. Ollama and image-generation model weights are
managed separately. Conversation, model and voice state stays in the user's
home directory across image updates.

## Build the RPMs

From the LocalMind checkout, run the package builder with Podman. Give it a new
output directory. It exports tracked files from the selected Git revisions and
writes package checksums and source revisions in that directory.

```sh
scripts/build-nizho-packages.sh ./nizho-rpms \
  /path/to/nizho-agent /path/to/nizho
```

Omit the last two arguments to build only JARVIS. Use a Nizho-agent revision
that supports `nizho-agent log verify --json` for `/nizho audit`. Optional
revision selectors are `LOCALMIND_PACKAGE_REF`, `NIZHO_AGENT_PACKAGE_REF` and
`NIZHO_PACKAGE_REF`. Each defaults to `HEAD` in its checkout.

## Build a private image

Verify the Nizho base with Nizho's image signing key, then build against the
verified digest. Publish the derived image only to a private registry under
your deployment signing policy. The package build keeps private sources out of
the public Nizho image workflow.

```sh
# NIZHO_BASE must be the verified ghcr.io/nizho-os/nizho@sha256:... reference.
podman build --build-arg "NIZHO_BASE=$NIZHO_BASE" \
  --tag localhost/nizho:jarvis ./nizho-rpms
```

Launch **JARVIS** from the desktop menu or run `@jarvis`. Use `@jarvis stop`
to stop its backend. To keep the service running after each desktop login,
run `systemctl --user enable --now localmind-jarvis.service`. Inspect startup
with `journalctl --user -u localmind-jarvis.service`. Package previews and
installs on Nizho use its system Flatpak service and existing PolicyKit action.

## Validate a disposable guest

Use the [Nizho guest instructions](https://github.com/nizho-os/nizho/blob/main/docs/ARCHON-VM.md#nizho-guest-gates)
to boot the derived image in QEMU/KVM. Run `packaging/nizho/test-guest.py seed`
as a fresh non-root test user and `packaging/nizho/test-guest.py verify` after
reboot. The script checks the user service, loopback binding, Archon service
discovery, saved conversation and audit bridge.

Run the Nizho repository's `scripts/vm/test-guest-apps.py` in that marked
disposable guest to exercise the signed Flatpak fixture and authorization.
Use the fixture's full application ref to test interactive JARVIS approval
from a local session with a PolicyKit authentication agent. Verify the active
bootc deployment and private user state after rollback in the same guest.
