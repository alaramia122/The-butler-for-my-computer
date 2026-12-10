# CI — включение за 2 клика (браузер)

Конфиг `ci/tests.yml` гоняет 135 тестов + CLI-дым на **ubuntu-latest и
windows-latest, Python 3.11/3.12**. Он лежит здесь, а не в `.github/workflows/`,
потому что fine-grained PAT с правом только Contents не может пушить
workflow-файлы (нужно право Workflows).

## Вариант A — через веб-интерфейс GitHub (рекомендуется, токен не нужен)
1. Откройте репозиторий → **Add file → Create new file**.
2. Имя файла: `.github/workflows/tests.yml`
3. Скопируйте содержимое `ci/tests.yml` (кнопка Raw → выделить всё).
4. **Commit changes** → вкладка **Actions** покажет зелёный прогон.

## Вариант B — дать токену право Workflows
GitHub → Settings → Developer settings → Fine-grained tokens → ваш токен →
Repository permissions → **Workflows: Read and write** → сохранить.
После этого агент может вернуть файл в `.github/workflows/tests.yml` и запушить.
