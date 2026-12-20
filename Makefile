.PHONY: build-TransactionFunction

build-TransactionFunction:
	python3 -m pip install --only-binary=:all: --platform manylinux2014_x86_64 --implementation cp --python-version 3.13 --target "$(ARTIFACTS_DIR)" 'pydantic==2.10.4'
	mkdir -p "$(ARTIFACTS_DIR)/services/api" "$(ARTIFACTS_DIR)/services/allocator" "$(ARTIFACTS_DIR)/apps/web"
	cp services/api/aws_workflow.py services/api/aws_inventory.py services/api/models.py "$(ARTIFACTS_DIR)/services/api/"
	cp services/allocator/engine.py "$(ARTIFACTS_DIR)/services/allocator/"
	cp apps/web/index.html "$(ARTIFACTS_DIR)/apps/web/"
