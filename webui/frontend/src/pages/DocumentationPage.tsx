import { useState } from "react";
import { BookOpen, Braces, Database, ExternalLink, GitBranch, Layers3, ShieldCheck } from "lucide-react";
import { Badge, CodeBlock, PageHeader, Panel } from "../ui";

const references = [
  { href: "/docs/parser-tools-contract.md", title: "Контракты инструментов", description: "Аргументы, результаты, ошибки и побочные эффекты tools." },
  { href: "/docs/parser-bricks-spec.md", title: "Literal, Atom и Composite", description: "Атомарность, грамматика дерева, зависимости и проверки." },
  { href: "/docs/parser-implementation-contract.md", title: "Контракт реализации", description: "Слои, SourceRef, выполнение, безопасность и остановка." },
  { href: "/docs/dag-v1-guide.md", title: "Руководство по Registry", description: "Запуск, replay, семантический поиск и PostgreSQL." },
  { href: "/research/049-quality-remediation.md", title: "R049 · Исправление качества", description: "Результаты cold/replay прогонов и известные ограничения." },
  { href: "/docs/parser-pack-yaml.md", title: "Экспорт Parser Pack YAML", description: "Скачивание парсера или Family, их зависимостей, Evidence и Research." },
  { href: "/docs/parser-constructor.md", title: "Конструктор парсеров", description: "Поиск и reuse, live preview, probe, Evidence и плавающий консультант." },
];

const topics = [
  { id: "start", label: "Начало работы", icon: Database },
  { id: "workflow", label: "Изменение и публикация", icon: GitBranch },
  { id: "components", label: "Компоненты и слои", icon: Braces },
  { id: "quality", label: "Evidence и качество", icon: ShieldCheck },
  { id: "modes", label: "Режимы и ограничения", icon: BookOpen },
] as const;

type Topic = typeof topics[number]["id"];

export default function DocumentationPage() {
  const [topic, setTopic] = useState<Topic>("start");
  return (
    <>
      <PageHeader eyebrow="РУКОВОДСТВО ОПЕРАТОРА" title="Как работать с реестром" description="Практические сценарии: от выбора базы и проверки неизвестной строки до публикации и анализа последствий." />
      <div className="documentation-layout">
        <nav className="documentation-nav" aria-label="Разделы документации">
          {topics.map(({ id, label, icon: Icon }, index) => <button key={id} className={topic === id ? "documentation-nav-item documentation-nav-active" : "documentation-nav-item"} onClick={() => setTopic(id)}><span>{index + 1}</span><Icon size={17} />{label}</button>)}
        </nav>
        <div className="documentation-content">
          {topic === "start" && <Panel>
            <div className="eyebrow">СЦЕНАРИЙ 1</div><h2>Подключить базу и проверить строку</h2>
            <h3>1. Выберите Registry</h3>
            <p>Нажмите <strong>«База данных»</strong> в верхней панели. Выберите одну из найденных баз PostgreSQL или введите полный URL. После подключения интерфейс перезагрузится: релиз, парсеры, Evidence и исследования будут прочитаны уже из новой базы.</p>
            <div className="doc-callout"><strong>Проверка:</strong><span>номер активного релиза отображается внизу бокового меню и на странице «Обзор». Пароль в текущем подключении скрывается.</span></div>
            <h3>2. Проверьте произвольный лог</h3>
            <p>Нажмите <strong>«Проверить строку»</strong>, вставьте один RAW без добавления кавычек и выполните dispatch по активному релизу. LLM для этого не нужна.</p>
            <div className="table-scroll"><table className="schema-table"><thead><tr><th>Результат</th><th>Что означает</th><th>Следующее действие</th></tr></thead><tbody>
              <tr><td><Badge tone="success">parsed · covered</Badge></td><td>Найден один подходящий парсер</td><td>Проверьте captures и residual</td></tr>
              <tr><td><Badge>rejected · unknown</Badge></td><td>Ни один парсер не подошёл; RAW и причина сохранены</td><td>Изучите диагностику, затем создайте парсер из RAW</td></tr>
              <tr><td><Badge tone="danger">rejected · ambiguous</Badge></td><td>Подошло несколько веток; запись явно отклонена</td><td>Уточните applicability или грамматику — не выбирайте ветку произвольно</td></tr>
            </tbody></table></div>
            <h3>3. Найдите существующие знания</h3>
            <p>В разделе <strong>«Парсеры»</strong> осмотрите дерево Family → ParserDefinition → Layer. В <strong>«Компонентах»</strong> раскройте дерево Composite → Atom/Literal. Используйте поиск, чтобы повторно применить существующие определения вместо создания дублей.</p>
          </Panel>}

          {topic === "workflow" && <Panel>
            <div className="eyebrow">СЦЕНАРИЙ 2</div><h2>Изменить парсер без влияния на активный релиз</h2>
            <ol className="operator-steps">
              <li><span>1</span><div><strong>Создайте черновик</strong><p>Откройте существующий парсер или начните с неизвестной RAW. Изменения сохраняются отдельно от опубликованного Registry.</p></div></li>
              <li><span>2</span><div><strong>Посмотрите diff</strong><p>Убедитесь, что добавлены, изменены или удалены только запланированные ParserDefinition и компоненты. Для изменённых сущностей доступны «до» и «после».</p></div></li>
              <li><span>3</span><div><strong>Проверьте компоненты и весь Registry</strong><p>Проверка Components находит локальные дефекты кирпичиков. Release проверяет зависимости, неоднозначность и Evidence всего реестра.</p></div></li>
              <li><span>4</span><div><strong>Запустите RAW</strong><p>Сверьте captures с ожиданием, убедитесь в пустом residual. При ошибке используйте failing_path, matched_prefix и remaining_input.</p></div></li>
              <li><span>5</span><div><strong>Опубликуйте новый релиз</strong><p>Публикация создаёт immutable snapshot. Старый релиз не перезаписывается, поэтому любое изменение остаётся видимым в истории.</p></div></li>
            </ol>
            <div className="doc-callout"><strong>После публикации</strong><span>Откройте «Релизы» → новый номер → «Изменения». Здесь виден фактический состав опубликованного diff, а не только количество сущностей.</span></div>
          </Panel>}

          {topic === "components" && <Panel>
            <div className="eyebrow">МОДЕЛЬ ДАННЫХ</div><h2>Из чего собирается разбор</h2>
            <div className="table-scroll"><table className="schema-table"><thead><tr><th>Тип</th><th>Правило выбора</th><th>Пример</th><th>Примеры обязательны</th></tr></thead><tbody>
              <tr><td><Badge tone="success">Literal</Badge></td><td>Закрытый набор точных строк</td><td><code>JAN | FEB | MAR</code></td><td>Положительные и отрицательные</td></tr>
              <tr><td><Badge tone="info">Atom</Badge></td><td>Одно динамическое значение; без собственных captures</td><td><code>IPV4, UINT, HEX</code></td><td>Положительные и отрицательные</td></tr>
              <tr><td><Badge tone="violet">Composite</Badge></td><td>Две и более самостоятельные смысловые части</td><td><code>TIMESTAMP = MONTH DAY YEAR TIME</code></td><td>Зависимости и примеры</td></tr>
            </tbody></table></div>
            <h3>Признак ошибки при проектировании</h3>
            <p>Если про сущность можно сказать «состоит из» и перечислить несколько динамических компонентов, это <strong>Composite</strong>, а не Atom. Например, timestamp состоит из месяца, дня, года и времени. Месяц из закрытого перечисления — Literal; число и время — отдельные Atom.</p>
            <CodeBlock>{`MONTH     Literal   Jan | Feb | ... | Dec\nDAY       Atom      число\nYEAR      Atom      число\nTIME      Atom      HH:MM:SS\nTIMESTAMP Composite MONTH DAY [YEAR] TIME`}</CodeBlock>
            <h3><Layers3 size={17} /> Слои и источники</h3>
            <p>На вкладке <strong>«Композиты»</strong> доступно дерево до Atom/Literal и количество зависимостей. На вкладках <strong>«Атомы»</strong> и <strong>«Литералы»</strong> раскройте компонент, чтобы увидеть все композиты и парсеры, где он участвует прямо или через вложенные зависимости, и перейти к ним.</p>
            <p>ParserDefinition исполняет слои по порядку. Первый слой читает <code>$raw</code>. Следующий может читать остаток предыдущего слоя или конкретное поле по JSONPath — например, XML внутри одной из веток JSON. Для codec не требуется универсальный Atom <code>.*</code>: источником служит Stage SourceRef.</p>
            <p><strong>Полный разбор:</strong> Atom и Literal проверяются fullmatch. Composite проходит слева направо, поэтому ошибка локализуется конкретным узлом и оставшейся частью входа.</p>
          </Panel>}

          {topic === "quality" && <Panel>
            <div className="eyebrow">СЦЕНАРИЙ 3</div><h2>Понять, насколько данные согласованы</h2>
            <h3>Evidence — это примеры определений, не боевой корпус</h3>
            <p>На странице <strong>«Примеры»</strong> собраны положительные и отрицательные Evidence всех опубликованных парсеров. Положительный пример содержит RAW и ожидаемые captures. Отрицательный показывает строку, которую парсер не должен принять.</p>
            <h3>Где искать конкретную ошибку</h3>
            <p>Страница <strong>«Качество»</strong> проверяет только положительные примеры. Таблица проблем показывает тип нарушения, parser_id, поле и RAW. Непустой residual у отрицательного примера не является дефектом.</p>
            <ul className="doc-list"><li><strong>missing_required</strong> — отсутствует обязательное поле.</li><li><strong>undocumented</strong> — ожидаемое поле не описано в RecordSchema.</li><li><strong>not_in_raw</strong> — значение нельзя проследить к исходной строке.</li><li><strong>type_errors</strong> — значение не соответствует заявленному типу.</li><li><strong>Наборы полей</strong> — несколько keysets у одного парсера: повод проверить, не смешаны ли разные формы события.</li></ul>
            <div className="doc-callout"><strong>Чего метрики не доказывают</strong><span>Ноль ошибок означает согласованность определений и ожиданий, но не истинность самой разметки. Смысловую правильность подтверждает независимый golden dataset.</span></div>
            <h3>ResearchReport</h3>
            <p>В <strong>«Исследованиях»</strong> проверьте суть события, структуру RAW, стратегию, схему полей и неопределённости. Наблюдаемое, предполагаемое и гипотезы различаются — не превращайте непроверенное утверждение в обязательное поле.</p>
          </Panel>}

          {topic === "modes" && <Panel>
            <div className="eyebrow">ЭКСПЛУАТАЦИЯ</div><h2>Что работает без модели</h2>
            <h3>Редактирование и выполнение</h3>
            <p>Выбор БД, просмотр сущностей, черновики, diff, детерминированные проверки, выполнение Grok/codec и публикация не требуют LLM. В режиме <code>PARSER_SEMANTIC_MODE=lexical</code> embedding-индекс не обязателен.</p>
            <CodeBlock>{`PARSER_DATABASE_URL=postgresql+psycopg://user:password@host:5432/registry\nPARSER_SEMANTIC_MODE=lexical`}</CodeBlock>
            <h3>Семантический поиск</h3>
            <p>Для настоящего поиска всех сущностей по смыслу нужен рабочий embedding provider через <code>EMBED_API_KEY</code>, <code>EMBED_API_BASE_URL</code> и <code>EMBED_API_MODEL</code>. Векторы — производный индекс, а не источник истины: источником остаётся опубликованный Registry.</p>
            <h3>Реранкер</h3>
            <p>Если отдельный rerank API не настроен, эта стадия пропускается. Обычная LLM не подменяет reranker.</p>
            <h3>Известная граница интерфейса</h3>
            <p>Это рабочее место автора парсеров, а не runtime-мониторинг SIEM. Здесь нет боевых событий и инцидентов: RAW на странице «Примеры» происходит только из Evidence.</p>
          </Panel>}
        </div>
      </div>
      <Panel>
        <div className="section-heading"><div><h2><BookOpen size={19} /> Полные спецификации</h2><p>Открываются в новой вкладке</p></div></div>
        <div className="doc-links">{references.map((document) => <a key={document.href} href={document.href} target="_blank" rel="noreferrer" className="doc-link"><div><strong>{document.title}</strong><p>{document.description}</p></div><ExternalLink size={17} /></a>)}</div>
      </Panel>
    </>
  );
}
