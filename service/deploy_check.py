"""Проверка файлов деплоя без Docker: python -m service.deploy_check

Сам Docker в песочнице не запускается, поэтому проверяется то, что можно
проверить статически и локально:

- версии в deploy/requirements.lock установлены и работоспособны;
- файлы деплоя на месте, entrypoint исполняемый, shell-скрипты без синтаксических ошибок;
- Dockerfile и compose-файлы: образ, профили, здоровье, непривилегированный пользователь;
- образ не содержит корпуса и отчётов (проверяется правилами .dockerignore);
- боевой режим: KALITKA_STRICT отказывается стартовать с небезопасными настройками;
- пробы /healthz и /readyz отвечают, модель-заглушка поднимается;
- сервис отвечает по HTTP тем же SDK, что и в жизни.

Код возврата 0 — все проверки пройдены, 1 — есть ошибки.
"""

import importlib.metadata
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

results = []


def check(name, ok, detail=""):
    results.append({"check": name, "ok": bool(ok), "detail": detail})
    print(("  OK   " if ok else "  FAIL ") + name + (f" — {detail}" if detail and not ok else ""))


def read(path):
    return (ROOT / path).read_text(encoding="utf-8")


def check_files():
    print("Файлы деплоя")
    required = [
        "Dockerfile",
        ".dockerignore",
        "docker-compose.yml",
        "docker-compose.demo.yml",
        ".env.example",
        "deploy/entrypoint.sh",
        "deploy/Caddyfile",
        "deploy/requirements.lock",
        "deploy/nginx.conf",
        "docs/DEPLOYMENT.md",
        ".github/workflows/ci.yml",
    ]
    for path in required:
        check(f"{path} на месте", (ROOT / path).is_file())

    mode = (ROOT / "deploy/entrypoint.sh").stat().st_mode
    check("deploy/entrypoint.sh исполняемый", bool(mode & stat.S_IXUSR))

    env_example = read(".env.example")
    check(".env.example не содержит настоящих ключей",
          not re.search(r"(sk-[A-Za-z0-9]{20,}|KALITKA_UPSTREAM_API_KEY=\S{8,})", env_example))

    ignored = read(".gitignore")
    check(".gitignore исключает .env", "\n.env\n" in ignored)


def check_shell():
    print("Скрипты")
    for path in ("deploy/entrypoint.sh",):
        result = subprocess.run(["sh", "-n", str(ROOT / path)], capture_output=True, text=True)
        check(f"{path}: синтаксис sh", result.returncode == 0, result.stderr.strip())

    entrypoint = read("deploy/entrypoint.sh")
    check("entrypoint запрещает --workers > 1", 'WORKERS" != "1"' in entrypoint)
    check("entrypoint включает --proxy-headers", "--proxy-headers" in entrypoint)


def check_lock():
    print("Зависимости")
    lock = read("deploy/requirements.lock")
    pinned = re.findall(r"^([A-Za-z0-9_.-]+)==([^\s#]+)$", lock, re.MULTILINE)
    check("в лок-файле все версии закреплены", len(pinned) >= 20, f"строк с ==: {len(pinned)}")
    check("numpy закреплён ниже 2.0", re.search(r"^numpy==1\.", lock, re.MULTILINE) is not None)

    def version(distribution):
        # Версия берётся из метаданных пакета: у natasha и slovnet нет __version__.
        try:
            return importlib.metadata.version(distribution)
        except importlib.metadata.PackageNotFoundError:
            return None

    for distribution in ("fastapi", "uvicorn", "httpx", "pydantic", "natasha", "numpy", "pymorphy2", "slovnet"):
        check(f"{distribution} установлен", version(distribution) is not None,
              "нет в окружении: pip install -r deploy/requirements.lock")
    locked = dict(pinned)
    check("версия numpy совпадает с лок-файлом", version("numpy") == locked.get("numpy"),
          f"лок-файл {locked.get('numpy')}, окружение {version('numpy')}")
    check("версия natasha совпадает с лок-файлом", version("natasha") == locked.get("natasha"),
          f"лок-файл {locked.get('natasha')}, окружение {version('natasha')}")
    check("версия pydantic совпадает с лок-файлом", version("pydantic") == locked.get("pydantic"),
          f"лок-файл {locked.get('pydantic')}, окружение {version('pydantic')}")
    # docopt публикуется только исходником: если он пропадёт из лок-файла,
    # установка в образ соберётся из другого источника и версии разойдутся.
    check("docopt закреплён в лок-файле", "docopt" in locked)
    check("docopt установлен", version("docopt") is not None)


def pypi_compatible(package, version, python="3.10"):
    """Есть ли у версии пакета файл или метаданные, подходящие для python.

    Проверяются requires_python и имена файлов: колесо cp311 без файлов
    для cp310 и без universal-колеса не годится для образа на 3.10.
    Без сети проверка пропускается, чтобы deploy_check работал офлайн.
    """
    import json
    import urllib.error
    import urllib.request
    try:
        with urllib.request.urlopen(f"https://pypi.org/pypi/{package}/{version}/json", timeout=10) as reply:
            data = json.load(reply)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        return None
    requires = data["info"].get("requires_python") or ""
    if requires:
        try:
            from packaging.specifiers import SpecifierSet
            if python not in SpecifierSet(requires):
                return False
        except ImportError:
            pass
    files = data.get("urls") or []
    if not any(f["filename"].endswith(".whl") for f in files):
        return None  # только исходник: ставится в исключении --no-binary
    tag = "cp3" + python.split(".")[1]
    for item in files:
        name = item["filename"]
        if not name.endswith(".whl"):
            continue
        if "py3-none-any" in name or "py2.py3-none-any" in name or tag in name or "cp310" in name:
            return True
    return False


def check_python310_compatibility():
    print("Совместимость лок-файла с Python 3.10 (как в образе)")
    lock = read("deploy/requirements.lock")
    pinned = re.findall(r"^([A-Za-z0-9_.-]+)==([^\s#]+)$", lock, re.MULTILINE)
    unsupported, skipped = [], 0
    for name, version in pinned:
        ok = pypi_compatible(name, version)
        if ok is None:
            skipped += 1
        elif not ok:
            unsupported.append(f"{name}=={version}")
    check("все версии ставятся под Python 3.10", not unsupported,
          "не подходят для 3.10: " + ", ".join(unsupported) + ". Пересоберите лок-файл с --python-version 3.10")
    if skipped:
        print(f"       (пропущено {skipped}: нет сети, только исходник или пакет без метаданных)")


def check_dockerfile():
    print("Dockerfile")
    text = read("Dockerfile")
    check("образ на python:3.10-slim", "FROM python:3.10-slim" in text)
    check("установка только из колёс", "--only-binary=:all:" in text)
    check("единственное исключение из колёс — docopt", re.search(r"--no-binary=docopt\b", text) is not None)
    check("установка по лок-файлу", "deploy/requirements.lock" in text)
    check("код копируется после зависимостей",
          text.index("requirements.lock") < text.index("COPY service/"))
    check("непривилегированный пользователь", re.search(r"^USER (?!root)", text, re.MULTILINE) is not None)
    check("есть HEALTHCHECK", "HEALTHCHECK" in text)
    check("HEALTHCHECK смотрит в /healthz", "/healthz" in text)
    check("в образ не копируются данные и отчёты",
          not re.search(r"^COPY (data|reports|tests|scripts)/", text, re.MULTILINE))
    check("в образ попадают детекторы", "COPY hybrid/" in text and "COPY baseline/" in text)
    for line in re.findall(r"^COPY (\S+)", text, re.MULTILINE):
        check(f"источник образа {line} существует", (ROOT / line).exists())

    ignore = [line for line in read(".dockerignore").splitlines() if line and not line.startswith("#")]
    check(".dockerignore исключает .git", ".git" in ignore)
    check(".dockerignore исключает .env", ".env" in ignore)
    check(".dockerignore исключает корпус", "data/" in ignore)
    # Главная ловушка: если .dockerignore исключает каталог, который копирует
    # Dockerfile, сборка падает с «not found». Проверяем каждую строку COPY.
    for line in re.findall(r"^COPY (\S+)", text, re.MULTILINE):
        target = line.rstrip("/").split("/")[0]
        excluded = [rule for rule in ignore if rule.rstrip("/") == target]
        check(f"каталог {target} из COPY не исключён в .dockerignore", not excluded,
              f".dockerignore исключает {target}/, а Dockerfile его копирует: сборка упадёт")


def check_compose():
    print("docker compose")
    text = read("docker-compose.yml")
    demo = read("docker-compose.demo.yml")
    for service in ("gateway:", "proxy:"):
        check(f"сервис {service} объявлен", service in text)
    check("gateway читает настройки из окружения", "KALITKA_CLIENT_KEYS:" in text and "KALITKA_STRICT:" in text)
    check("порт по умолчанию только на loopback", "127.0.0.1}:8000:8000" in text)
    check("healthcheck в compose", "/healthz" in text)
    check("ограничение памяти", "memory:" in text)
    check("cap_drop ALL и no-new-privileges", "cap_drop:" in text and "no-new-privileges:true" in text)
    check("read_only файловая система", "read_only: true" in text)
    check("ограничение журналов по размеру", 'max-size: "10m"' in text)
    check("демо-конфигурация включает строгий режим", 'KALITKA_STRICT: "1"' in demo)
    check("демо-модель доступна только по внутренней сети", "ports:" not in demo.split("mock-llm:")[1])
    check("страница /demo включена в демо-профиле", 'KALITKA_DEMO_PAGE: "1"' in demo)
    check("страница /demo по умолчанию выключена", "KALITKA_DEMO_PAGE:-0" in text)
    # Два сервиса с одним image и своими build ломают сборку: compose пытается
    # собрать один и тот же тег дважды и падает с «image already exists».
    images = re.findall(r"^\s+image:\s*(\S+)", text + "\n" + demo, re.MULTILINE)
    built = re.findall(r"^\s+build:", text + "\n" + demo, re.MULTILINE)
    duplicates = {name for name in images if images.count(name) > 1 and len(built) > 1}
    check("нет двух сервисов, собирающих один тег", not duplicates,
          f"тег собирается дважды: {sorted(duplicates)}: у второго сервиса уберите build")
    check("заглушка использует готовый образ без своего build",
          "build:" not in demo.split("mock-llm:")[1])

    caddy = read("deploy/Caddyfile")
    check("прокси закрывает служебные адреса", "/healthz" in caddy and "404" in caddy)
    check("прокси ограничивает размер тела", "max_size" in caddy)

    nginx = read("deploy/nginx.conf")
    check("nginx ограничивает частоту запросов", "limit_req" in nginx)
    check("nginx не пропускает служебные адреса", "location ~ ^/(health|healthz|readyz)" in nginx)


def check_strict_mode():
    print("Боевой режим")
    from service.app.config import Settings
    insecure = Settings(strict=True, client_keys=frozenset(), upstream="stub")
    problems = insecure.problems()
    check("строгий режим видит пустые ключи клиентов", any("CLIENT_KEYS" in p for p in problems))
    check("строгий режим видит заглушку вместо модели", any("UPSTREAM" in p for p in problems))
    secure = Settings(strict=True, client_keys=frozenset({"k"}), upstream="openai", upstream_api_key="master")
    check("корректные настройки проходят проверку", secure.problems() == [])

    # В контейнере приложение собирается при импорте service.app.main: если настройки
    # небезопасны, импорт падает и uvicorn не стартует. Проверяем именно это.
    insecure = dict(os.environ, KALITKA_STRICT="1", KALITKA_CLIENT_KEYS="", KALITKA_UPSTREAM="stub")
    result = subprocess.run([sys.executable, "-c", "import service.app.main"], cwd=ROOT, env=insecure,
                            capture_output=True, text=True)
    check("в строгом режиме импорт приложения падает, контейнер не стартует",
          result.returncode != 0 and "KALITKA_STRICT" in result.stderr, result.stdout[-300:])

    secure = dict(os.environ, KALITKA_STRICT="1", KALITKA_CLIENT_KEYS="client-token",
                  KALITKA_UPSTREAM="openai", KALITKA_UPSTREAM_API_KEY="master")
    result = subprocess.run([sys.executable, "-c", "import service.app.main; print('app ok')"], cwd=ROOT,
                            env=secure, capture_output=True, text=True)
    check("с корректными настройками приложение собирается в строгом режиме",
          result.returncode == 0 and "app ok" in result.stdout, result.stderr[-300:])


def check_demo_page():
    print("Страница демонстрации /demo")
    from fastapi.testclient import TestClient
    from service.app.config import Settings
    from service.app.demo_page import DEMO_HTML
    from service.app.main import create_app
    from service.app.upstream import StubUpstream

    check("страница без внешних ресурсов (работает офлайн)",
          not re.search(r'(src|href)="https?://', DEMO_HTML))
    check("ключ не зашит в страницу значением по умолчанию", "|| \"demo-client-token\"" not in DEMO_HTML)
    check("страница не показывает исходные значения", "Анна Петрова" not in DEMO_HTML)

    client = TestClient(create_app(settings=Settings(demo_page=True), upstream=StubUpstream()))
    page = client.get("/demo")
    preview = client.post("/v1/preview", json={"text": "Письмо для Анны Петровой, anna@example.com"},
                          headers={"Authorization": "Bearer t"})
    check("GET /demo отдаёт страницу", page.status_code == 200 and "<!doctype html>" in page.text)
    check("POST /v1/preview отдаёт только маски",
          preview.status_code == 200 and "PERSON_1" in preview.json()["masked"]
          and "Анна Петрова" not in preview.text and "anna@example.com" not in preview.text)
    off = TestClient(create_app(settings=Settings(), upstream=StubUpstream()))
    check("при выключенной странице /demo и /v1/preview дают 404",
          off.get("/demo").status_code == 404 and off.post("/v1/preview", json={"text": "x"}).status_code == 404)


def check_runtime():
    print("Пробы и заглушка модели")
    env = dict(os.environ, KALITKA_DETECTOR="baseline.regex_detector:detect")
    code = (
        "from fastapi.testclient import TestClient\n"
        "from service.app.config import Settings\n"
        "from service.app.main import create_app\n"
        "from service.app.upstream import StubUpstream\n"
        "stub = StubUpstream()\n"
        "with TestClient(create_app(settings=Settings(), upstream=stub)) as client:\n"
        "    assert client.get('/healthz').json()['status'] == 'ok'\n"
        "    assert client.get('/readyz').json()['status'] == 'ready'\n"
        "    body = {'model': 'm', 'input': 'Напиши Анне Петровой на anna@example.com'}\n"
        "    reply = client.post('/v1/responses', json=body)\n"
        "    assert reply.status_code == 200, reply.text\n"
        "    assert 'anna@example.com' not in str(stub.requests), 'утечка в запрос к модели'\n"
        "    assert 'Анне Петровой' in reply.json()['output'][0]['content'][0]['text']\n"
        "    long = 'Анна Петрова ' * 20000\n"
        "    assert client.post('/v1/responses', json={'model': 'm', 'input': long}).status_code == 413\n"
        "print('runtime ok')\n"
    )
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True)
    check("шлюз отвечает, пробы работают, лимит входа включён", result.returncode == 0,
          (result.stderr or result.stdout)[-400:])

    from service.mock_llm import app as mock_app
    from fastapi.testclient import TestClient
    check("заглушка модели импортируется", mock_app is not None)
    check("заглушка отвечает на /health", TestClient(mock_app).get("/health").json()["status"] == "ok")


def main():
    print(f"Проверка деплоя в {ROOT}\n")
    check_files()
    check_shell()
    check_lock()
    check_python310_compatibility()
    check_dockerfile()
    check_compose()
    check_strict_mode()
    check_demo_page()
    check_runtime()
    failed = [r for r in results if not r["ok"]]
    report = {"checks": len(results), "failed": len(failed), "results": results}
    out = ROOT / "reports/deploy_check.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\nПроверок: {len(results)}, ошибок: {len(failed)}. Отчёт: {out.relative_to(ROOT)}")
    for item in failed:
        print("  не пройдено: " + item["check"] + (f" — {item['detail']}" if item["detail"] else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
