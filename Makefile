# SPDX-FileCopyrightText: 2026 ELIXIR On-Cloud <cloud-service@elixir-europe.org>
#
# SPDX-License-Identifier: Apache-2.0

# The live demo on a laptop (see docs/adoption/testbed.md): Docker with
# Compose v2 and nothing else. `make demo` builds and starts it and waits
# until it's healthy; `make demo-down` stops it. `make demo-remote` starts it
# with a TRS and a WES of your own (see docs/adoption/prototype.md).
#
# Ports, if 8000 or 8080 are taken: make demo DEMO_PORT=18000 DEMO_TRS_PORT=18080

COMPOSE = docker compose -f prototype/compose.yaml
DEMO_PORT ?= 8000
DEMO_TRS_PORT ?= 8080
# The stub and the host run as the user running make (as root through sudo:
# the user who called sudo), so that they can read examples/ even if the
# checkout isn't readable by others (e.g., cloned with umask 077)
MAKE_UID := $(shell id -u)
MAKE_GID := $(shell id -g)
DEMO_UID ?= $(if $(filter 0,$(MAKE_UID)),$(or $(SUDO_UID),0),$(MAKE_UID))
DEMO_GID ?= $(if $(filter 0,$(MAKE_UID)),$(or $(SUDO_GID),0),$(MAKE_GID))
PYTHON ?= python3
export DEMO_PORT DEMO_TRS_PORT DEMO_UID DEMO_GID

# Arguments show up in process lists and in the shell history
ifeq ($(origin WES_TOKEN),command line)
$(error Don't give the token as an argument of make: export WES_TOKEN instead)
endif

.PHONY: help demo demo-remote demo-start demo-logs demo-down demo-clean demo-checksums

help:
	@echo "make demo            build and start the demo, then open http://127.0.0.1:$(DEMO_PORT)/"
	@echo "make demo-remote     as demo, with the TRS of TRS_URL and the WES of WES_URL"
	@echo "make demo-start      start the demo without building, e.g., offline"
	@echo "make demo-logs       follow the logs of the stub and the host"
	@echo "make demo-down       stop the demo and remove its containers"
	@echo "make demo-clean      as demo-down, and remove the image too"
	@echo "make demo-checksums  set the checksums of examples/workflows/ after editing a descriptor"

# What to open, once the stack is up
define DEMO_URLS
	@echo
	@echo "The demo is running: open http://127.0.0.1:$(DEMO_PORT)/"
	@echo "TRS stub: http://127.0.0.1:$(DEMO_TRS_PORT)/ga4gh/trs/v2/tools"
	@echo "Edit examples/workflows/*/ga4gh-io.schema.json and reload the page."
	@echo "Logs: make demo-logs. Stop: make demo-down."
endef

# TRS_URL, WES_URL, WES_PROFILE and a WES token of the shell or of a .env file
# would point the stack elsewhere, change the run requests or send credentials:
# empty values override them, and compose.yaml then uses its defaults
LOCAL_ONLY = env TRS_URL= WES_URL= WES_TOKEN= WES_TOKEN_FILE= WES_PROFILE=

demo:
	$(LOCAL_ONLY) $(COMPOSE) up --detach --build --wait
	$(DEMO_URLS)

# Sends run requests to WES_URL for workflows of TRS_URL. Settings come from the
# shell only: unset ones are passed as empty, so that a .env file adds nothing
# that isn't printed. The token is never printed or an argument, and the URLs
# only once the host has accepted them, as it refuses those with credentials
demo-remote:
	@test -n "$$TRS_URL" || { echo "TRS_URL is not set: export the base URL of the TRS API, such as https://trs.example.org/ga4gh/trs/v2" >&2; exit 2; }
	@test -n "$$WES_URL" || { echo "WES_URL is not set: export the base URL of the WES API, such as https://wes.example.org/ga4gh/wes/v1" >&2; exit 2; }
	@: "$${WES_TOKEN=}" "$${WES_TOKEN_FILE=}" "$${WES_PROFILE=}"; \
	export WES_TOKEN WES_TOKEN_FILE WES_PROFILE; \
	$(COMPOSE) up --detach --build --wait || { \
		echo "The demo did not start. An earlier one may still run with its old settings: make demo-down stops it." >&2; \
		echo "The last lines of the host:" >&2; \
		$(COMPOSE) logs --no-log-prefix --tail 5 host >&2; \
		exit 1; \
	}; \
	token=none; \
	test -z "$$WES_TOKEN$$WES_TOKEN_FILE" || token="sent to the WES"; \
	printf '%s\n' "" \
		"The demo is running: open http://127.0.0.1:$(DEMO_PORT)/" \
		"TRS: $$TRS_URL" \
		"WES: $$WES_URL" \
		"WES profile: $${WES_PROFILE:-none}" \
		"WES token: $$token" \
		"\"Send to WES\" on the page starts a run there." \
		"Logs: make demo-logs. Stop: make demo-down."

# The image of an earlier `make demo`, without a network
demo-start:
	$(LOCAL_ONLY) $(COMPOSE) up --detach --no-build --pull never --wait
	$(DEMO_URLS)

demo-logs:
	$(COMPOSE) logs --follow

demo-down:
	$(COMPOSE) down

demo-clean:
	$(COMPOSE) down --rmi all

demo-checksums:
	$(PYTHON) examples/demo/checksums.py
