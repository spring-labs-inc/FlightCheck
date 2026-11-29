@AGENTS.md

Claude contributors: follow the shared maintainer workflow for every implementation task. `/flightcheck` is an explicit entry point to the same procedure; it does not change root activation policy. `/flightcheck-init` (setup) and `/flightcheck-audit` (read-only audit) never start a flight. Read [Claude setup and qualification](setup/README.md#claude-code) before the first flight.
