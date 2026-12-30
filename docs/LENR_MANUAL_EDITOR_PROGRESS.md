# LENR Manual Editor — контрольная точка (30.12.2026)

Статус: **DRAFT, не production, не включать публичную форму**.

## Исходное состояние
- Код: main 4204266df580dbe61cbe1e75aacb733dbd33c90c; последнее подтверждённое состояние из TASK_PROGRESS (2).md: lenr-data 4b57b70e, 546 публикаций, 40 активных источников, 66 каналов. Это контрольная точка, не текущий пересчёт всей базы.
- /adm — публичная статическая диагностика. GitHub Pages не предоставляет серверную запись. Не использовать public state.json для служебных комментариев, личных данных, черновиков, непроверенных переводов и полного аудита.
- Существующие механизмы: monitor.keys, network.Client (публичный DNS и pinned connect, robots/redirects), archive.build, import_records.merge, LENR Collection с publish_only, общая очередь Pages и HTTPS verify_public. Не создавать альтернативную базу публикаций.
- Выбор владельца: бесплатный Cloudflare Worker + D1; Cloudflare аккаунт и настройка Access ещё не предоставлены. Исходники и тесты не требуют секретов.

## Реализовано в данной контрольной точке
- scripts/lenr/manual_editor.py — слой подтверждённых публичных изменений в существующем items: нормализация URL, проверка дублей по monitor.keys, стабильный ID, минимальная публикация без перевода и тизера, дата обнаружения, optimistic revision, отдельные группы защищённых полей, функция сохранения блокировок при автоматическом слиянии, delta для приватного журнала. Этот модуль пока не подключён к автоматическим писателям/доставке.
- services/lenr-editor — Worker с публичной приёмкой предложения в приватный D1 (отключена по умолчанию), Turnstile, атомарные почасовые лимиты IP+общий, ограничение тела, нормализация URL, уникальность URL предложения, CORS только для 387.su, авторизация Access JWT RS256 с проверкой подписей, issuer/audience/expiration/email allowlist, административное чтение и отклонение/возврат предложений, защищённый экран /admin/. Worker не делает запросов к пользовательским URL и не имеет GitHub PAT.
- assets/lenr-suggest.js и scripts/lenr/editor_form.py — opt-in форма с Turnstile и минимальной разметкой; пока не встраивается в генератор Pages.
- Тесты: python -m unittest scripts.test_lenr_manual_editor -v (9), node --test services/lenr-editor/worker.test.mjs (3). Они пройдены локально с компонентами main, моком Turnstile, SQLite вместо D1 и реальными тестовыми RSA подписями. Это НЕ боевые интеграционные проверки.
- Прямой git clone в данном исполнителе не удался из-за недоверенной TLS цепочки. Не отключали TLS; релевантные исходники получены через GitHub connector. FULL CI не запускался локально. Не сливать до FULL CI.

## Настройка бесплатного контура (владелец)
1. Создать бесплатный аккаунт Cloudflare, не активировать Workers Paid. Workers & Pages → D1 → создать private database lenr-editor, сохранить database ID.
2. Создать бесплатный Turnstile widget для 387.su, action lenr_suggest; сохранить публичный sitekey и secret. Секреты не помещать в Git, чат или public JS.
3. В рабочем checkout этой ветки перейти в services/lenr-editor. Скопировать wrangler.example.toml в локальный wrangler.toml, заменить database_id. Указать PUBLIC_ORIGIN=https://387.su. PUBLIC_ENABLED оставить false. Установить Wrangler по официальной документации Cloudflare, выполнить npx wrangler login; npx wrangler d1 execute lenr-editor --remote --file=schema.sql; затем npx wrangler deploy.
4. Zero Trust → Access → Applications: настроить self-hosted application для защищённых routes конкретного Worker /api/admin/* и /admin/*. Политика Allow — только адрес владельца, без Bypass. Проверить, поддерживает ли выбранный workers.dev hostname path-specific Access; если нет, нужен собственный поддомен зоны Cloudflare, без изменения DNS основного Pages сайта. Если это невозможно, остановиться и согласовать другой метод защищённой авторизации.
5. Скопировать Team domain (https://TEAM.cloudflareaccess.com), Application Audience AUD и email владельца в Access vars конфигурации. Не хранить адрес владельца в public Git. npx wrangler secret put TURNSTILE_SECRET; npx wrangler secret put RATE_SECRET (случайный независимый секрет, например из openssl rand -hex 32); снова npx wrangler deploy.
6. Проверить неавторизованный запрос /api/admin/suggestions: HTTP 403 (либо редирект Access с последующим отказом). Авторизованный запрос должен вернуть PRIVATE JSON, а /admin/ — экран предложений. Проверка public POST до включения возвращает 503 NOT_CONFIGURED. Открывать публичную приёмку и выкладывать кнопку только после интеграции, боевой проверки и согласования общего лимита.
7. Полный редактор карточек пока недоступен; /admin/ Worker — пока только очередь предложений. Сообщить разработчику только несекретные URL Worker, sitekey и факт настройки Access; никаких токенов в переписку.

## Следующий этап перед production
1. Доверенный мост: D1 хранит предложения/черновики/дельты истории и команды, но не полный архив публикаций. Worker admin UI/API под Access проверяет каждую операцию и CSRF. Приватный журнал операций с идемпотентным op_id и outbox, lease/retry, результат и fingerprint. CI забирает только команды по scoped secret, не передаёт actor/comment в public state или логи.
2. Запись через существующую очередь concurrency 387-news-lenr-collection с последней версией ветки, CAS record revision и обычным fast-forward. При одновременной записи отменить или повторить по fresh state. Для журнала reconcile op_id после сбоя между Git push и D1 acknowledgement. Не считать действие опубликованным до проверки новой версии по HTTPS.
3. Интегрировать field locks на всех автоматических точках записи: import_records.merge, monitor.collect, radar.list_ready, enrichment, источники canonicalize, исторические и recovery merge, policy_review. Проверка удаления/слияния защищённой записи и снятия/возврата публикации. Выделить видимый набор в archive/publish/status и диагностике, сохранить стабильные ID/даты. Проверить все другие писатели по точечному поиску. Сейчас функция защиты является заготовкой, не включена.
4. Получение метаданных переиспользует network.Client и parse/DOI adapters. Публичный Worker не разрешает SSRF — сетевой запрос выполняется только доверенным ограниченным runner с DNS pinning. Уникальность предложений дополнить сверкой опубликованных URL/DOI и вероятных дублей.
5. Админ UI четыре вкладки, search/page, форма, предпросмотр/перевод, preview и подтверждение, ручное заполнение без ИИ, приватный аудит/undo. Gemini только после подтверждения free quota; нет доступного перевода — durable queue, retry и ручное поле. Публичная форма с Turnstile и текущей вёрсткой, после пройденных проверок.
6. Полный CI, штатная Pages доставка, проверка 25 сценариев задания, Chromium mobile и HTTPS. Без фиктивных публичных карточек. Не включать автоматическое размещение публичных предложений по умолчанию.
7. После принятия PR и подключения сервиса — измерить фактическое время от сохранения до HTTPS. До этого 5-минутный SLA не подтверждён.

Официальные инструкции:
- https://developers.cloudflare.com/d1/platform/pricing/
- https://developers.cloudflare.com/turnstile/plans/
- https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/validating-json/
- https://developers.cloudflare.com/workers/configuration/routing/custom-domains/
