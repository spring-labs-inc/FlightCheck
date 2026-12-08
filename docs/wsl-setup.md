# Experimental setup on Windows with WSL 2

FlightCheck requires a POSIX environment; native Windows is unsupported. WSL 2
is an **experimental**, unqualified option. This guide is a starting point, not
a claim that every Windows, distribution, client or browser combination has
been tested. The commands below use Ubuntu in WSL 2. Other distributions need
their own package-manager commands. Keep the project, Python, FlightCheck and
coding client execution in the same WSL distribution unless you have verified
a supported remote configuration.

## 1. Install and enter WSL 2

In **Windows PowerShell as administrator**, run:

```powershell
wsl --install
```

Restart Windows if prompted, open Ubuntu from the Start menu and create its
Linux username and password. If WSL is already installed, or installation
fails, follow [Microsoft's installation guide](https://learn.microsoft.com/windows/wsl/install).
In Windows PowerShell, check the installed distribution and its version:

```powershell
wsl --list --verbose
```

The Ubuntu row must show version `2`. If it shows `1`, back up important files
before using Microsoft's [conversion instructions](https://learn.microsoft.com/windows/wsl/basic-commands#set-wsl-version-to-1-or-2).
If there is no Ubuntu row, use the installation guide to install a distribution.

Open **Ubuntu**, or run `wsl -d Ubuntu` from PowerShell (substitute the actual
distribution name). Run the remaining shell commands in that Ubuntu terminal,
not PowerShell or a native Windows Python prompt. Confirm the context:

```sh
uname -s
printf "%s\n" "$WSL_DISTRO_NAME"
pwd
```

`uname -s` should print `Linux`; record the distribution name too. If
`WSL_DISTRO_NAME` is empty, confirm the distribution with your WSL/client tools
before continuing. The PowerShell version check above establishes WSL 2; Linux
alone does not.

## 2. Prepare the project and tools

For a new Ubuntu installation, install the prerequisites in Ubuntu (this changes
the distribution and may prompt for your Linux password):

```sh
sudo apt update
sudo apt install git python3 python3-venv python3-pip
```

Check `git --version` and `python3 --version`; FlightCheck needs Python 3.9 or
later and a working `venv`. If your Ubuntu release supplies an older Python,
install a supported persistent Python by your organization's approved method
and use its executable consistently in place of `python3`. Test `venv` using
the installation command below; a missing `ensurepip` or `venv` error usually
means the matching Ubuntu venv package is missing.

Use the actual project checkout in the Linux filesystem, such as under `~/src`.
For a private repository, first configure GitHub authentication in the Ubuntu
shell using your organization's approved method. If you need a clone, replace
the example URL and folder name with your own values:

```sh
mkdir -p ~/src
cd ~/src
git clone "https://github.com/OWNER/REPOSITORY.git" &&
  cd REPOSITORY &&
  git rev-parse --show-toplevel && git remote -v
```

Use your existing checkout instead if appropriate; do not clone over it. Confirm
the root and expected GitHub remote. A remote listing does not prove push access.
A Windows path and a WSL path can refer to different checkouts. Use the same
actual checkout for setup and the coding client.

## 3. Install and configure FlightCheck

From the project root in Ubuntu, install the PyPI tool in a separate persistent
virtual environment, then invoke it by its full path:

```sh
python3 -m venv "$HOME/.local/share/flightcheck/tool" &&
  "$HOME/.local/share/flightcheck/tool/bin/python" -m pip install flightcheck &&
  "$HOME/.local/share/flightcheck/tool/bin/flightcheck" --version &&
  "$HOME/.local/share/flightcheck/tool/bin/flightcheck" init .
```

Choose the adapter for your client, confirm the project's persistent Python,
default branch and private evidence location, and enter its real non-mutating
check. Review and approve the preview. Once setup says `Setup verified`, run:

```sh
"$HOME/.local/share/flightcheck/tool/bin/flightcheck" doctor .
```

Look for `ready_for_client_probe`. This is not proof of client discovery or
browser rendering. In a fresh shell the full path above still works; the
README's `export PATH=...` only changes the current shell. Before launching
your client, run `export PATH="$HOME/.local/share/flightcheck/tool/bin:$PATH"`
in the same Ubuntu terminal, so the client inherits the tool path. If desired, follow
your shell's documentation to add that directory to PATH persistently. Keep
this tool environment and the separately selected project Python installed.
For installer details and recovery, see [Setup](../setup/README.md).

## 4. Verify the client and first flight

Install and start your chosen Linux CLI in this same Ubuntu environment, using
its vendor's instructions: [Codex CLI](https://learn.chatgpt.com/docs/cli) or
[Claude Code](https://code.claude.com/docs/en/quickstart). From the project root,
launch the client and start a fresh chat. Verify its execution host and project
root and distribution using its own supported tools. Compare `printf "%s\n"
"$WSL_DISTRO_NAME"` and `git rev-parse --show-toplevel` from the client
with the results in your Ubuntu terminal; if the distribution name is missing,
use the client's supported host information to establish it. A Windows desktop app opening a WSL
folder does not by itself prove that commands run in the same distribution or
checkout. For a desktop or remote client, consult its vendor's WSL guidance and
verify the actual host, checkout and permissions; stop if you cannot establish
them. Do not assume desktop integration is qualified by this guide.

In the fresh chat, check skill discovery: type `$` for Codex or `/` for Claude
and look for `flightcheck-init`, `flightcheck`, `flightcheck-audit` and
`flightcheck-card`. Follow the README's settings review step. If skills
are missing, verify the selected adapter, checkout and fresh session, then use
[setup troubleshooting](../setup/README.md#troubleshooting). A successful doctor
alone does not establish discovery.

Before relying on independent reviews, verify the actual reviewer session can
read the required evidence and is read-only, has no secret or provider-write
access, and cannot run checks or executable hooks. Use synthetic canaries and
follow the [reviewer boundary instructions](../setup/README.md#branded-skills-discovery-and-upgrades).
The synthetic probe must demonstrate required packet reads, denied secret-canary
reads, and unavailable writes, shell/check execution, provider tools and
delegation; inspect effective hooks as well. If the boundary or required
evidence access cannot be verified, keep review pending. WSL and this particular
client/runtime combination remain unverified until observed in your environment.
Before an issue-based flight, use the client's supported GitHub access to
read the intended issue in the correct repository. If access fails, resolve
authentication and permissions in WSL using your organization's approved
method; a configured Git remote does not establish issue access. Once those
prerequisites are satisfied, follow the README's first-flight step.

The card listener runs on loopback. During a flight, verify publication on the
WSL host, then separately open the provided route in the Windows browser and
confirm the intended task and candidate actually render. Windows normally can
reach WSL services through `localhost`, but networking and security settings
can affect this; see [Microsoft's networking guide](https://learn.microsoft.com/windows/wsl/networking).
Do not expose the listener publicly. Host HTTP success alone does not prove
Windows browser reachability or rendering. If the card is unavailable, use
`$flightcheck-card` or `/flightcheck-card` in the appropriate client and follow
its recovery instructions; see the [status-card guide](status-card.md).

## Troubleshooting

- **Wrong shell or WSL version:** verify `wsl --list --verbose` in PowerShell,
  then open the intended WSL 2 distribution before running Linux commands.
- **Python, venv, Git or pip fails:** check their versions and Ubuntu packages;
  use the matching `python3-venv` package and a supported persistent Python.
- **`flightcheck` is not found in a fresh shell:** use the full executable path
  in step 3 or configure PATH for that shell; do not reinstall the project.
- **Client cannot find skills or uses another checkout:** verify the adapter,
  start a fresh session and compare the client's execution host and project root
  with the terminal. Follow the linked setup troubleshooting guide.
- **The browser cannot open the card:** first recover and verify the WSL
  listener, then check the Windows browser route separately. Follow the card
  recovery guidance and your organization's network policy; do not disable
  security controls merely to make the page reachable.
