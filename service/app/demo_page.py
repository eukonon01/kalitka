"""Страница наглядной демонстрации шлюза: GET /demo (включается KALITKA_DEMO_PAGE=1).

Одна страница без внешних зависимостей: HTML, CSS и немного JS внутри.
Слева — текст клиента, справа — что увидит модель, снизу — что получил клиент.
Ключ вводится в поле и хранится только в памяти вкладки: страница статическая,
ключ в неё не подставляется и в журнал сервера не попадает.

Порядок работы: предпросмотр (/v1/preview, только маски) → запрос к модели
(/v1/responses), в ответе исходные данные. Так видно все три состояния сразу.
"""

DEMO_HTML = r"""<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Kalitka AI — что видит нейросеть</title>
<style>
  :root {
    --bg: #0f1115; --panel: #171a21; --panel2: #1d2129; --line: #2a2f3a;
    --text: #e6e9ef; --muted: #98a2b3; --accent: #4f8cff;
    --mask: #ffcc66; --mask-bg: #3a2f14; --ok: #4ade80; --bad: #f87171;
  }
  * { box-sizing: border-box; }
  body { margin: 0; background: var(--bg); color: var(--text);
         font: 15px/1.55 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
  header { padding: 18px 24px; border-bottom: 1px solid var(--line);
           display: flex; align-items: baseline; gap: 14px; flex-wrap: wrap; }
  h1 { font-size: 18px; margin: 0; font-weight: 600; }
  header .sub { color: var(--muted); font-size: 13px; }
  .status { margin-left: auto; font-size: 13px; color: var(--muted); display: flex; gap: 14px; }
  .dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%;
         background: var(--muted); margin-right: 5px; }
  .dot.ok { background: var(--ok); } .dot.bad { background: var(--bad); }
  main { padding: 20px 24px 40px; max-width: 1400px; margin: 0 auto; }
  .controls { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; margin-bottom: 16px; }
  input[type=password], input[type=text] {
    background: var(--panel2); border: 1px solid var(--line); color: var(--text);
    padding: 9px 11px; border-radius: 8px; font: inherit; }
  input[type=password] { width: 260px; }
  button { background: var(--accent); color: #08121f; border: 0; padding: 10px 16px;
           border-radius: 8px; font: inherit; font-weight: 600; cursor: pointer; }
  button.ghost { background: var(--panel2); color: var(--text); border: 1px solid var(--line); font-weight: 500; }
  button:disabled { opacity: .5; cursor: default; }
  label.check { color: var(--muted); font-size: 14px; display: flex; align-items: center; gap: 6px; }
  .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
  @media (max-width: 900px) { .grid { grid-template-columns: 1fr; } }
  section { background: var(--panel); border: 1px solid var(--line); border-radius: 12px;
            display: flex; flex-direction: column; min-height: 260px; }
  section h2 { font-size: 13px; text-transform: uppercase; letter-spacing: .06em;
               color: var(--muted); margin: 0; padding: 13px 16px; border-bottom: 1px solid var(--line);
               display: flex; align-items: center; gap: 8px; }
  section h2 .badge { font-size: 11px; padding: 2px 7px; border-radius: 20px;
                      background: var(--panel2); color: var(--muted); text-transform: none; letter-spacing: 0; }
  .body { padding: 14px 16px; flex: 1; overflow: auto; }
  textarea { width: 100%; min-height: 180px; resize: vertical; background: var(--panel2);
             border: 1px solid var(--line); color: var(--text); border-radius: 8px;
             padding: 12px; font: 14px/1.6 ui-monospace, SFMono-Regular, Menlo, monospace; }
  .out { white-space: pre-wrap; font: 14px/1.65 ui-monospace, SFMono-Regular, Menlo, monospace; }
  mark { background: var(--mask-bg); color: var(--mask); padding: 1px 4px; border-radius: 4px;
         font-weight: 600; }
  .counts { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 4px; }
  .chip { font-size: 12px; padding: 3px 9px; border-radius: 20px; background: var(--panel2);
          border: 1px solid var(--line); color: var(--muted); }
  .chip b { color: var(--text); font-weight: 600; }
  .chips-line { padding: 10px 16px; border-top: 1px solid var(--line); min-height: 46px; }
  .muted { color: var(--muted); }
  .err { color: var(--bad); white-space: pre-wrap; font: 13px/1.5 ui-monospace, monospace; }
  .wide { grid-column: 1 / -1; min-height: 0; }
  .examples { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 14px; }
  .examples button { font-size: 13px; padding: 7px 11px; }
  .note { color: var(--muted); font-size: 12.5px; margin-top: 10px; }
  code { background: var(--panel2); padding: 1px 5px; border-radius: 4px; font-size: 13px; }
</style>
</head>
<body>
<header>
  <h1>Kalitka AI</h1>
  <span class="sub">что уходит в нейросеть и что получает клиент</span>
  <span class="status">
    <span><span id="dot-gw" class="dot"></span><span id="st-gw">шлюз: проверяю…</span></span>
    <span><span id="dot-up" class="dot"></span><span id="st-up">модель: —</span></span>
  </span>
</header>

<main>
  <div class="controls">
    <input id="key" type="password" placeholder="Ключ клиента (в демо: demo-client-token)" autocomplete="off" spellcheck="false">
    <label class="check"><input id="masked-mode" type="checkbox"> ответ с масками</label>
    <button id="go">Прогнать через шлюз</button>
    <button id="clear" class="ghost">Очистить</button>
  </div>

  <div class="examples">
    <span class="muted" style="align-self:center;font-size:13px">Примеры:</span>
    <button class="ghost" data-example="letter">письмо с паспортом</button>
    <button class="ghost" data-example="bank">переписка о переводе</button>
    <button class="ghost" data-example="trap">ловушки: артикул и книга</button>
    <button class="ghost" data-example="tatar">имя не из словаря</button>
  </div>

  <div class="grid">
    <section>
      <h2>1. Текст клиента <span class="badge">остаётся у вас</span></h2>
      <div class="body"><textarea id="input" spellcheck="false"></textarea></div>
    </section>

    <section>
      <h2>2. Что уходит модели <span class="badge" id="badge-masked">маски</span></h2>
      <div class="body"><div id="masked" class="out muted">Нажмите «Прогнать через шлюз».</div></div>
      <div id="counts" class="counts chips-line"></div>
    </section>

    <section class="wide">
      <h2>3. Ответ модели <span class="badge">то, что вернула нейросеть</span></h2>
      <div class="body"><div id="model" class="out muted">—</div></div>
    </section>

    <section class="wide">
      <h2>4. Ответ клиенту <span class="badge" id="badge-final">исходные данные восстановлены</span></h2>
      <div class="body"><div id="final" class="out muted">—</div></div>
    </section>
  </div>

  <p class="note">
    Порядок: текст уходит детектору, найденные данные заменяются масками
    (<code>PERSON_n</code>, <code>PHONE_n</code>), модели отправляется только текст с масками,
    а в ответе шлюз возвращает ваши значения на место. Маски после предпросмотра
    уничтожаются: таблица соответствий живёт только один запрос. Ключ вводится вручную
    и в страницу не зашит: в демо-режиме это <code>demo-client-token</code>.
  </p>
</main>

<script>
const EXAMPLES = {
  letter: "Добрый день! Направляю данные для договора: Сафин Ильшат Маратович, паспорт 99 05 123456, выдан 12.03.2019. Связь: +7 (000) 214-55-90, ilshat.safin@example.com. Адрес регистрации: г. Казань, ул. Декабристов, д. 81, кв. 64. С уважением, Мирослава Ковальчук.",
  bank: "Привет! Это Иван Петров. Переведи, пожалуйста, 45 000 рублей на карту Анны Петровой до пятницы. Её телефон 8 912 345 67 89, почта anna@example.com. Паспорт для банка: 45 08 123456.",
  trap: "Проверьте заказ № 4512 393757 от 12 марта, артикул 99 АВ 001234 и трек-номер 8 800 555 35 35. Книгу «Анна Каренина» и торт «Анна Павлова» доставим к юбилею Петра Ильича Чайковского.",
  tatar: "Салам, Гульшат Ринатовна! Передайте, пожалуйста, документы Мирославе Ковальчук. Захару нужно позвонить в посольство, его номер 8 000 555 12 34."
};

const $ = (id) => document.getElementById(id);
const esc = (s) => s.replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]));

function highlight(masked) {
  return esc(masked).replace(/\b(PERSON|PHONE|EMAIL|ADDRESS|DOCUMENT)_\d+\b/g, "<mark>$1</mark>");
}

function renderChips(counts) {
  const labels = { PERSON: "имена", PHONE: "телефоны", EMAIL: "почта", ADDRESS: "адреса", DOCUMENT: "документы" };
  const items = Object.entries(counts || {});
  $("counts").innerHTML = items.length
    ? '<span class="chip">заменено: <b>' + items.reduce((a, [, v]) => a + v, 0) + "</b></span>" +
      items.map(([k, v]) => '<span class="chip">' + (labels[k] || k) + ": <b>" + v + "</b></span>").join("")
    : '<span class="chip">персональных данных не найдено</span>';
}

function key() { return $("key").value.trim(); }

async function probe() {
  for (const [id, url, name] of [["gw", "/healthz", "шлюз"], ["up", "/readyz", "модель"]]) {
    try {
      const r = await fetch(url);
      const data = await r.json();
      $(`dot-${id}`).className = "dot " + (r.ok ? "ok" : "bad");
      $(`st-${id}`).textContent = name + ": " + (r.ok ? (data.status || "ok") : "нет");
    } catch (e) {
      $(`dot-${id}`).className = "dot bad";
      $(`st-${id}`).textContent = name + ": нет связи";
    }
  }
}

async function run() {
  const text = $("input").value.trim();
  const btn = $("go");
  if (!key()) {
    $("masked").className = "err";
    $("masked").textContent = "Сначала введите ключ клиента в поле сверху. " +
      "В демо-режиме это demo-client-token.";
    $("key").focus(); return;
  }
  if (!text) { $("input").focus(); return; }
  btn.disabled = true;
  $("masked").className = "out muted"; $("masked").textContent = "ищу персональные данные…";
  $("model").className = "out muted"; $("model").textContent = "жду модель…";
  $("final").className = "out muted"; $("final").textContent = "—";
  try {
    const preview = await fetch("/v1/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json", "Authorization": "Bearer " + key() },
      body: JSON.stringify({ text })
    });
    const pv = await preview.json();
    if (!preview.ok) throw new Error(pv.error ? pv.error.message : "ошибка предпросмотра");
    $("masked").className = "out";
    $("masked").innerHTML = highlight(pv.masked);
    renderChips(pv.counts);
    $("badge-masked").textContent = "масок: " + Object.values(pv.counts || {}).reduce((a, b) => a + b, 0);

    const mode = $("masked-mode").checked ? "masked" : "restore";
    const reply = await fetch("/v1/responses", {
      method: "POST",
      headers: { "Content-Type": "application/json", "Authorization": "Bearer " + key(),
                 "X-Kalitka-Mode": mode },
      body: JSON.stringify({ model: "gpt-4.1-mini", input: text, store: false })
    });
    const data = await reply.json();
    if (!reply.ok) throw new Error(data.error ? data.error.message : "ошибка шлюза");
    const out = (data.output || []).flatMap((i) => i.content || [])
      .filter((c) => c.type === "output_text").map((c) => c.text).join("\n");
    $("model").className = "out";
    $("model").textContent = pv.masked;
    $("final").className = "out";
    $("final").textContent = out || "(пустой ответ)";
    $("badge-final").textContent = mode === "restore" ? "исходные данные восстановлены" : "ответ в виде масок";
  } catch (e) {
    const msg = "Ошибка: " + e.message;
    $("masked").className = "err"; $("masked").textContent = msg;
    $("model").className = "out muted"; $("model").textContent = "—";
    $("final").className = "out muted"; $("final").textContent = "—";
  } finally {
    btn.disabled = false;
  }
}

document.querySelectorAll("[data-example]").forEach((b) => {
  b.addEventListener("click", () => { $("input").value = EXAMPLES[b.dataset.example]; });
});
$("go").addEventListener("click", run);
$("clear").addEventListener("click", () => {
  $("input").value = ""; $("masked").textContent = "Нажмите «Прогнать через шлюз».";
  $("masked").className = "out muted"; $("model").textContent = "—"; $("model").className = "out muted";
  $("final").textContent = "—"; $("final").className = "out muted"; $("counts").innerHTML = "";
});
$("input").addEventListener("keydown", (e) => { if ((e.metaKey || e.ctrlKey) && e.key === "Enter") run(); });
$("input").value = EXAMPLES.letter;
probe();
</script>
</body>
</html>
"""
