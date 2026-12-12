# daedalus – the Windows build VM

A disposable Windows 11 Pro VM on lenora (VM 200, `daedalus.home`) for building
MSIs from the Rust projects with WiX. The design and the reasoning behind it are
in `CLAUDE.md`. This page covers using it.

## Day to day

| To | Do |
|---|---|
| Start it | Proxmox UI, or `qm start 200` on lenora. It does not start with lenora. |
| Stop or reboot it | Shut down from Windows, the Proxmox UI, or `qm shutdown 200` / `qm reboot 200` |
| Get in | RDP to `daedalus.home` as `peet`, or `ssh peet@daedalus.home` (PowerShell) |
| Build | `cargo build --release`, then `wix build` or `dotnet build` on the `.wixproj` |

Starting and stopping it is never drift: OpenTofu ignores whether it runs.

## Fresh install

Use this when it has not been used for a while, or anything on it is in doubt.
It **destroys the VM and its disk**: push anything you want to keep first.

From the repo, on a machine with OpenTofu and `homelab-private`:

```sh
cd ~/projects/homelab
git switch main && git pull origin main
cd infra
scripts/tofu.sh apply -replace=proxmox_virtual_environment_vm.daedalus
```

Read the plan before answering `yes`. It should say `1 to add, 0 to change, 1 to
destroy`, for `daedalus` alone. The VM comes back with the same ID, MAC and
address and installs itself with no input:

1. Windows Setup, about 15 minutes, with several reboots.
2. The first logon runs `daedalus-setup.ps1`, about 30 minutes: guest tools,
   OpenSSH, Build Tools, Rust, .NET, WiX, Git, VS Code. Watch it in the Proxmox
   console if you like.
3. It restarts once more and is ready.

Then check the result:

```sh
ssh peet@daedalus.home 'Get-Content C:\daedalus-setup.status'
```

`ok` means everything installed. `failed: <steps>` names what did not;
`C:\daedalus-setup.log` has the detail. Every step is safe to repeat, so after a
failure run the script again as administrator from the config drive (the CD
labelled `DAEDALUS_CFG`): `powershell -ExecutionPolicy Bypass -File D:\daedalus-setup.ps1`.

After a reinstall, ssh warns that the host key changed. Remove the old one with
`ssh-keygen -R daedalus.home`.

## Changing what gets installed

Edit the versions and packages at the top of `lenora/daedalus-setup.ps1`, or the
answer file `lenora/autounattend.xml`, by pull request. After the merge, run the
lenora play so the config ISO is rebuilt, then do a fresh install:

```sh
cd ~/projects/homelab/infra/ansible
ansible-playbook platform.yml --limit lenora
```

## A newer Windows ISO

Upload it to `/hddpool/media/software/OS/Microsoft/` on lenora. Point
`lenora_daedalus_windows_iso` in `infra/ansible/roles/lenora/vars/main.yml` at it,
by pull request, and confirm it still has a "Windows 11 Pro" edition. After the
merge, run the lenora play as above (it rebuilds `daedalus-install.iso`), then
do a fresh install.
