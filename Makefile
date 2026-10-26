lint: ## Проверить линтерами код в репозитории
	ruff check ./app

format: ## Запустить автоформатер
	ruff check --fix ./app

run: ## runs fastapi dev server
	fastapi dev app/main.py --port 8001

list: ## Отобразить список доступных команд и их описание
	@echo "Cписок доступных команд:"
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-30s\033[0m %s\n", $$1, $$2}'
