# daedalus

A Windows 11 VM for building the Rust projects' Windows installers with WiX:
**VM 200, `daedalus.home`, 192.168.8.70**, in the `Non-Production` pool. It is
used now and then, may sit off for months, and is **disposable**. Nothing on it
is kept, and a clean reinstall is one command that runs unattended to the end.
`README.md` is the how-to for a person: using it and reinstalling it.

| | |
|---|---|
| Guest | `infra/tofu/guests.tf`, `daedalus` – OVMF with Secure Boot keys, TPM 2.0, MAC `BC:24:11:57:1D:0E` |
| Media | `infra/ansible/roles/lenora/tasks/daedalus.yml`, in `platform.yml` – a person runs it |
| Files | `lenora/` – the answer file, the first-logon script, the SSH keys it accepts |
| Secrets | `homelab-private/daedalus/secrets.env`: `ADMIN_PASSWORD`, for the local account `peet` |
| Backups | None of the disk (`backup = false`). Code lives in Forgejo; the VM is rebuilt, not restored |
| Activation | None, by choice: it installs Pro with Microsoft's generic key and runs unactivated |

## What a fresh install gives you

Windows 11 Pro, en-GB with a UK keyboard, Paris time, a local administrator
`peet`, and:

- Rust (rustup, the stable `x86_64-pc-windows-msvc` toolchain, clippy, rustfmt)
  and Visual Studio 2022 Build Tools with the C++ workload, which that
  toolchain links with
- the .NET 10 SDK and **WiX 6.0.2** as a dotnet global tool (`wix`), with the
  UI and Util extensions
- Git and VS Code
- RDP on :3389 (with NLA), and OpenSSH on :22 accepting the keys in
  `lenora/administrators_authorized_keys`, with PowerShell as its shell
- the VirtIO guest tools, so Proxmox sees its address and shuts it down
  cleanly

Versions are pinned at the top of `lenora/daedalus-setup.ps1`. Changing one is a
pull request and then a reinstall. Windows Update is left on its defaults.

## Using it

- **Start, stop, reboot:** the Proxmox UI or `qm start 200` / `qm shutdown 200`
  on lenora. It does not start with lenora (`on_boot = false`). OpenTofu ignores
  whether it is running, so turning it on or off is never drift.
- **Get in:** RDP to `daedalus.home` as `peet`, or `ssh peet@daedalus.home`.
- **Reinstall from scratch,** from `infra/` in the checkout, after `git pull`:

  ```sh
  scripts/tofu.sh apply -replace=proxmox_virtual_environment_vm.daedalus
  ```

  That destroys the VM, its disk, EFI vars and TPM, and makes a new one with the
  same ID and MAC, which boots straight into Setup. About 50 minutes later it
  has restarted with everything above. Check `C:\daedalus-setup.status`: it says
  `ok`, or `failed:` and the steps that failed. `C:\daedalus-setup.log` has the
  detail. Every step is safe to repeat: after a failure, run
  `daedalus-setup.ps1` again from the CD drive as administrator.

  `tofu-apply.sh` refuses a replace, so only a person does this, and that is
  deliberate. Unlike every other guest, daedalus has no `prevent_destroy`.

## How the install runs unattended

One ISO in the `isos` storage, **`daedalus-install.iso`**, built on lenora by the
role. It is one ISO because the OpenTofu provider attaches only one CD drive. It is
the Windows ISO with two changes:

- **It boots `efisys_noprompt.bin`** in place of `efisys.bin`. The stock loader
  waits a few seconds for "Press any key to boot from CD or DVD" and then falls
  through, which no unattended install can answer.
- **The staged files are added at its root:** `autounattend.xml`, which Setup
  finds at the root of any drive; `daedalus-setup.ps1`; the SSH keys; the
  VirtIO guest tools; and `$WinPEDriver$`, with the vioscsi, NetKVM, vioserial
  and Balloon drivers from virtio-win. Setup loads that folder into WinPE (so it
  can see the disk at all) and into the installed system.

It reads the source as UDF, because `install.wim` is over 4 GB, and takes under
a minute. `/var/lib/homelab-daedalus/install.source` records the source ISO's
path, size and mtime plus a hash of the staged files. The ISO is rebuilt
whenever either changes, and a rebuild that failed halfway is retried. It holds
the password, so it is mode 0600.

The disk boots first and the ISO second, so a fresh VM's empty disk falls
through to Setup, and every later boot is Windows. The ISO stays attached for
good.

Until the Windows ISO is on lenora and `ADMIN_PASSWORD` is filled in, the role
skips all of this with a message rather than failing, so it never blocks the
rest of lenora's role.

**A newer Windows ISO:** put it in `/hddpool/media/software/OS/Microsoft/`, point
`lenora_daedalus_windows_iso` at it (role `vars/main.yml`), and check that its
edition name still matches `lenora_daedalus_edition`
(`wiminfo` from `wimtools`, on
`sources/install.wim` in the mounted ISO). Then merge, run `platform.yml` for
lenora, and reinstall.

**Tested end to end** on 12 December 2026, with build 26300.9457, in a throwaway
VM set up like this one. It took about 50 minutes from first boot to
`ok`, and needed no input. Afterwards `cargo build` and `wix build` turned a
hello-world into an MSI over SSH.

## Invariants

1. **Keep the MAC.** The router's reservation (.70) and the ULA in DNS both key
   off it. `daedalus-setup.ps1` turns off Windows' random IPv6 interface
   identifiers so the ULA is the EUI-64 one, like every other guest.
2. **It stays out of `FLEET` and Prometheus**, like sally. Windows cannot run
   the fleet's roles, and a host that is off for months would make `host-down`
   useless. Nothing on it is a service. It is in the `Non-Production` pool, so
   the nightly backup job sees it, but only the VM config, EFI vars and TPM
   state are backed up.
3. **The answer file wipes disk 0** without asking. It is only ever attached to
   this VM.
4. **`agent.wait_for_ip` is disabled** in `guests.tf`. The guest agent arrives
   with the guest tools at the end of the install, and OpenTofu must not wait
   for it.
5. **OpenTofu ignores `machine`.** Proxmox pins a Windows guest to the QEMU
   machine version current when it is created (`pc-q35-11.1` the first
   time), because Windows can lose its device setup when that changes under
   it. `guests.tf` says `q35`, and without the ignore every plan wanted to
   undo the pin and CI failed on the drift. A reinstall takes whatever
   version is current then.

## Building it

Two pull requests, because the VM needs its ISO to exist before OpenTofu
creates it.

1. The media: this directory, the role and the secret's manifest line. Then a
   person fills `ADMIN_PASSWORD` in `homelab-private/daedalus/secrets.env`, runs
   `infra/scripts/vault.py import`, uploads the Windows ISO, and runs
   `ansible-playbook platform.yml --limit lenora` from `infra/ansible`.
2. The guest and its DNS records. Before merging, a person adds the router
   reservation: `BC:24:11:57:1D:0E` → 192.168.8.70, name `daedalus`. The merge
   creates and starts the VM, and the install begins.

## Notes

- **WiX 7** (7.0.1 as of December 2026) is out. 6.0.2 is pinned because that
  was the version chosen. Before moving to 7, read its licensing terms: WiX
  now carries the Open Source Maintenance Fee.
- **cargo-wix** is not installed. As far as is known here it drives the WiX v3
  tools (candle, light), not v6's `wix build`. Add it to the script if a
  project needs it.
