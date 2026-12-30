![hayashi lib · Telegram for Python](assets/banner.png)

# hayashi lib

[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-276853)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-AGPL--3.0--only-276853)](LICENSE)

Асинхронная библиотека Telegram для независимых Python-проектов. Поддерживает Bot API, подключённые аккаунты и добровольное подключение пользовательской сессии. [Hayashi Core](https://github.com/soslaxx/hayashi) использует этот же публичный API.

## Быстрый старт

Из локального клона `hayashi-lib` выполните

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install .
python examples/ping.py
```

В PowerShell для активации используйте `.venv\Scripts\Activate.ps1`. Приложению нужны переменные окружения `BOT_TOKEN` и `OWNER_ID`. Передайте их через менеджер секретов. Не добавляйте токен в исходники или историю команд. Пакет ещё не опубликован на PyPI. Имя импорта `hayashi_lib` выбрано из-за [занятого пространства имён hayashi](https://pypi.org/project/hayashi/).

```python
import os

from hayashi_lib import Client, Message, filters

app = Client(bot_token=os.environ["BOT_TOKEN"])
owner = int(os.environ["OWNER_ID"])


@app.on_business_message(filters.outgoing, filters.command("ping", prefixes="."))
async def ping(client: Client, message: Message) -> None:
    if message.sender_id == owner:
        await message.reply("pong!")


if __name__ == "__main__":
    app.run()
```

Для подключённых чатов включите режим Business у бота в BotFather, выберите бота в автоматизации чатов Telegram и разрешите ответы. Попробуйте `.ping` в разрешённой личной переписке после входящего сообщения. Telegram ограничивает ответы окном 24 часов. Доставка вручную отправленных команд проверяется для конкретного аккаунта. Для проверки обычного Bot API используйте личный чат с ботом и [готовый пример](examples/ping.py).

## Уровни доступа

Для [операций с подключённым профилем](docs/API.md#businessaccount) используйте `BusinessAccount(client, connection_id, owner_id)`. Перед каждым вызовом `await account.perform(method, **params)` библиотека запрашивает актуальные права и проверяет владельца. Через Bot API доступны сообщения, профиль, истории, подарки и Stars. Приложение должно отдельно подтвердить намерение владельца перед изменениями и списаниями.

| Режим | Получение событий | Отправка | Ограничения |
| --- | --- | --- | --- |
| Bot API | Обычные и Business-обновления | От бота или подключённого аккаунта | Права подключения и окно ответа устанавливает Telegram |
| Session | Исходящие сообщения выбранных чатов | От авторизованного пользователя | При установке `python -m pip install '.[session]'` и явном разрешении |
| Hybrid | Оба источника с дедупликацией при `dispatch` | Через исходный транспорт | Доступ сессии задаётся отдельно для каждой операции и чата |

Сессия даёт серверу широкие полномочия. Для обычного бота она не нужна. Библиотека не хранит ключи сессий на диске. Приложение отвечает за авторизацию пользователей, шифрование, отозванные разрешения и долговременную дедупликацию. Любой код с прямым доступом к клиенту считается доверенным.

## Материалы

- [Справочник API и примеры](docs/API.md) · [Обоснование решений и Telegram API](docs/ARCHITECTURE.md)
- [Документация всей платформы](https://github.com/soslaxx/hayashi-docs) · [Приложение](https://github.com/soslaxx/hayashi)
- [Разработка](CONTRIBUTING.md) · [Безопасность](SECURITY.md) · [История версий](CHANGELOG.md)

Серия 0.x находится в разработке. Критичные приложения должны фиксировать точную проверенную версию. Лицензия [AGPL-3.0-only](LICENSE).
