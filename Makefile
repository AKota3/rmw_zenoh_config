SHELL := /bin/bash
ROLE ?=
RUN_USER ?= $(shell id -un)
DEVICES ?=
DEVICE ?=

.PHONY: install update uninstall purge status logs check
install:
	sudo bash scripts/manage.sh install "$(ROLE)" "$(RUN_USER)" "$(DEVICE)" "$(DEVICES)"
update:
	sudo bash scripts/manage.sh update "$(DEVICE)" "$(DEVICES)"
uninstall:
	sudo bash scripts/manage.sh uninstall
purge:
	sudo bash scripts/manage.sh purge
status:
	systemctl status rmw-zenoh-router.service
logs:
	journalctl -u rmw-zenoh-router.service -f
check:
	bash -n scripts/manage.sh scripts/start-rmw-zenoh-router scripts/ros-env.sh scripts/zenoh-capture.sh scripts/manage-capture.sh
	python3 -m unittest discover -s tests -v

.PHONY: capture-install capture-update capture-uninstall capture-start capture-stop capture-status
capture-install:
	sudo bash scripts/manage-capture.sh install
capture-update:
	sudo bash scripts/manage-capture.sh update
capture-uninstall:
	sudo bash scripts/manage-capture.sh uninstall
capture-start:
	sudo systemctl start zenoh-capture.service
capture-stop:
	sudo systemctl stop zenoh-capture.service
capture-status:
	systemctl status zenoh-capture.service --no-pager
