.PHONY: backend-bootstrap backend-check qa-smoke frontend-bootstrap frontend-check full-check pre-push pre-push-full install-hooks backup

backend-bootstrap:
	bash scripts/bootstrap_backend.sh

backend-check:
	bash scripts/check_backend.sh

qa-smoke:
	bash scripts/smoke_qa.sh

frontend-bootstrap:
	bash scripts/bootstrap_frontend.sh

frontend-check:
	bash scripts/check_frontend.sh

full-check:
	bash scripts/check_all.sh

pre-push:
	bash scripts/pre_push.sh

pre-push-full:
	bash scripts/pre_push.sh --full

install-hooks:
	bash scripts/install_hooks.sh

backup:
	bash scripts/backup_db.sh
