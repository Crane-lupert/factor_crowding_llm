# X1 — factor_crowding_llm

> **Path**: D:\vscode\factor_crowding_llm
> **Type**: discovery-form (Gate G ✓), daemon-free 권장 (Gate F lifted 2026-04-28)
> **HF Pod**: methodology + capacity (G-Research QR / Man AHL Solutions / Cubist allocation / AQR 자체)
> **Duration**: 3 주 (Phase 0 Week 1 + Phase 1 Week 2-3, Day-by-Day gate)
> **Spend cap**: OpenRouter $30
> **Reference-validation**: `d:/vscode/meta-harness/audits/2026-04-27-factor-crowding-reference-validation.md`

## 0. 한 줄

AQR / Bridgewater / Two Sigma 의 paper / Daily Observations / blog / interview transcript → 3-vendor LLM ensemble (Opus 4.7 + Sonnet 4.7 + Llama-3.3-70B / Gemma-2-27B) 5-class factor mention sentiment (over-weight / under-weight / neutral / hedge / contrarian) per (fund, factor, time-stamp). 13F SEC EDGAR submissions API → 각 fund factor exposure (FF5 + momentum + quality + low-vol + BAB). Cross-fund consensus matrix (N×M) → clustering → high cluster = *crowded factor*. R1000 firm crowding-weighted exposure cross-section: low score uncrowded long / high score crowded short. 2025 Aug quant unwind retroactive replay + factor-by-factor forward leading indicator. **Asness-Frazzini-Pedersen 흡수 risk (incremental Sharpe ≥ 0.3) + 2025 Aug unwind sample 1 single-event risk (factor-by-factor breakdown 으로 multi-observation 확보)** 가 핵심 risk axis.

## 1. 강제 규칙 (Karpathy 4 + harness)

1. **Think Before Coding**: 매 task 시작 시 1줄 가설 명시.
2. **Simplicity First**: standard tool 우선, 신규 abstraction 회피.
3. **Surgical Changes**: 작은 단위 commit. 한 commit = 한 이유.
4. **Goal-Driven Execution**: HF QR scout-worthy bar (Gate A-H) 기준.
5. **Daemon-free 권장 (Gate F lifted)** — 단 13F SEC EDGAR submissions API 직접 사용 OK (M1 settings.json `_note_gate_f_lifted` 정합).
6. **Sequential Decisions**: 사용자에게 묻지 않음 (overnight). 단 mechanical trigger fire / 48h-kill-gate / Phase transition / scoop / external 30분+ 차단 / Phase 1 trigger #2 (Asness-FP incremental gate) / Phase 1 trigger #3 (2025 unwind retroactive validation gate) 시만 보고.
7. **3-vendor ensemble 의무** (Gate E single-vendor 금지).
8. **F1-1 Partial-dispatch tentative-label**: dispatch < 95% 또는 minority class n < 20 시 trigger 자동 lock 금지 — *tentative*.
9. **F1-2 Gate H sample power 사전 측정** — required n_min 역산 + Bonferroni-K 보정 후 critical 와 expected effect size 일치 검증.
10. **F1-3 Expectation-prior layer 의무**: factor mention *absolute level* 단독 검정 금지 — analyst factor-tilt consensus / options-implied factor risk premium / prior factor return runup 동시 등록 + output *consensus surprise vs baseline* 으로 변환.
11. **F1-4 Cohort stratum 분리**: Stratum-A (2020-2022 COVID/QE peak) / Stratum-B (2023-2024 rate-hike cycle) / Stratum-C (2025 Aug unwind) — single-event 위험 회피.
12. **F1-5 Streaming dispatch trigger evaluation rule**: long-running (>30min) 의 trigger eval 은 *완료 알림 후*.
13. **F1-6 Two-layer reporting**: Layer-A mechanism / Layer-D tradability 분리.
14. **C2 lesson (Day 1 first-fetch dry-run 5 endpoint 의무)** — 1개라도 차단 시 즉시 ABANDONED (block class = federated identity wall 한정). Cloudflare/PerimeterX → curl_cffi 시도 의무.
15. **Y lesson (data-validity 4-cat trigger)** — input-layer trigger 사전 등록 (sample availability / rater methodology / coverage).

## 2. Phase 0 (Day 1-7)

### 2.1 작업
- Day 1: skeleton + manifest.py + resume.py + **Day 1 first-fetch dry-run 5 endpoint** (AQR SSRN + Bridgewater public + Two Sigma blog + 13F SEC EDGAR submissions API + Compustat-or-yfinance factor exposure source) + Asness-Frazzini-Pedersen 2018 + Patton-Ramadorai 2013 + 2025 Aug unwind 보도 full read + arxiv weekly monitor + OpenRouter client_id 등록 + daemon-free hook (단 SEC submissions API 허용)
- Day 2: top 50 fund 리스트 확정 + fund-name → CIK mapping dict + 13F SEC submissions API client skeleton (token-bucket 10 req/sec) + letter scraper skeleton (AQR + Bridgewater + Two Sigma + Wayback fallback)
- Day 3-4: letter scrape (50 fund × 2 letter/y × 5y → ~500 letter target) + 13F filings fetch (50 fund × quarterly × 5y → ~1,000 filings target) + factor exposure compute skeleton (FF5+momentum+quality+low-vol+BAB)
- Day 5: **Letter scrape coverage audit** (≥ 70% threshold) + **13F access audit** (≥ 80% threshold) + n=20 oracle 5-class factor mention sentiment schema + LABELER_GUIDE.md
- Day 6: n=20 oracle 3-vendor Fleiss κ 측정 (5-class) + 5→3-class fallback (필요 시) + n=10 full-pipeline dry-run
- Day 7: **Phase 0 EOD 6-AND kill gate** (sample availability + n=10 dry-run + κ + spend + scoop + Day 1 first-fetch verify) + Phase 0 → Phase 1 transition or ABANDONED

### 2.2 Phase 0 EOD 6-AND kill gate (Day 7 EOD)
| # | metric | threshold | action if FAIL |
|---|---|---|---|
| 1 | letter scrape coverage | ≥ 70% (top 50 fund × 2 letter/y × 5y → ≥ 350 letter) | 1회 universe / fallback 보강, 재미달 → ABANDONED |
| 2 | 13F SEC submissions API access | ≥ 80% (top 50 fund × quarterly × 5y → ≥ 800 filings) | 1회 universe / period 보강, 재미달 → ABANDONED |
| 3 | n=10 full-pipeline dry-run | ≥ 7/10 통과 | 단계 보강 1회만, 재미달 → ABANDONED |
| 4 | 3-vendor Fleiss κ | ≥ 0.6 (5-class) OR ≥ 0.7 (3-class fallback) | 5→3-class 1회 fallback, 재미달 → ABANDONED |
| 5 | OpenRouter spend | ≤ $8 Phase 0 cap | 초과 → Phase 1 진입 보류 |
| 6 | scoop / reference invalidation | arxiv/SSRN/AQR/Bridgewater/Two Sigma 동일 angle paper 부재 | scoop → 즉시 ABANDONED |

**+ Day 1 first-fetch verify (Phase 0 entry gate, Day 7 재확인)**: 5 endpoint 모두 HTTP 200 + magic bytes.

### 2.3 Phase 0 abandon trigger (4-cat 각 ≥1)
1. [Data-validity] Day 1 first-fetch 5 endpoint 1개라도 federated-identity-wall 차단 → 즉시 ABANDONED (보강 시도 없이)
2. [Data-validity] letter scrape coverage < 70% Day 5 EOD → 1회 보강, 재미달 ABANDONED
3. [Data-validity] 13F SEC submissions API access < 80% Day 5 EOD → 1회 보강, 재미달 ABANDONED
4. [Data-validity] n=10 dry-run < 7/10 Day 7 EOD → 단계 보강 1회만
5. [Mechanism] 3-vendor Fleiss κ < 0.6 (5-class) → 3-class fallback 1회
6. [Resource] OpenRouter > $8 Phase 0 cap → Phase 1 진입 보류
7. [Product-market] scoop / Asness-FP 2024+ 후속 paper 출현 → 즉시 ABANDONED

## 3. Phase 1 (Day 8-21)

### 3.1 작업
- Day 8-10: Full sample expansion (50 fund × 5 letter/y × 10y → ~2,500 letter, 3-vendor → ~7,500 LLM call). 50 fund × quarterly × 10y → ~2,000 13F filings × ~500 holdings ≈ 1M holding-quarter-fund rows. R1000 × 10y quarterly ≈ 160K firm-quarter cross-section.
- Day 11-13: LLM dispatch 완료 (≥ 95%) + 5-class classification 결과 majority vote + per-class κ + 13F holdings → factor exposure (FF5+momentum+quality+low-vol+BAB regression on holdings × yfinance returns + Ken French data library) + cross-fund consensus matrix (N×M) + clustering → crowding score per factor + R1000 firm crowding-weighted exposure
- Day 14: **Phase 1 mid-checkpoint** (cross-fund consensus matrix consistency Pearson ρ ≥ 0.3 잠정 + cross-LLM 부호 일치 + Layer-A vs Layer-D 분리)
- Day 15-16: **Stratum 분리 측정** (F1-4 lesson) — Stratum-A (2020-2022) / Stratum-B (2023-2024) / Stratum-C (2025 Aug unwind). + Anticipation runup metric (factor 60d pre-event return)
- Day 17-18: **두 핵심 gate (X1 특수)**:
  - (a) **Asness-Frazzini-Pedersen 흡수 risk gate** (Phase 1 trigger #2): Two-step regression. Step 1 baseline = quantitative-only (13F exposure × Asness-FP capacity score). Step 2 full = quantitative + qualitative LLM letter side. **Δ Sharpe ≥ 0.3 통과 시 narrow novelty 유지**. < 0.3 → writeup-only freeze (full kill 아님 — negative incremental publishable).
  - (b) **2025 Aug unwind retroactive validation gate** (Phase 1 trigger #3): factor-by-factor breakdown (≥ 5 factor) 의 cross-fund consensus 변화 (pre-event 60d) ↔ unwind magnitude (event-day return) regression. Forward leading indicator R² ≥ 0.3 + lag ≥ 1d (leading) 통과 시 narrow novelty 유지. < 0.3 → writeup-only freeze.
- Day 19-20: Streamlit dashboard 5-page (Page 1 overview / Page 2 letter scrape coverage + 13F access audit / Page 3 cross-fund consensus matrix / Page 4 R1000 crowding-weighted firm cross-section / Page 5 2025 Aug unwind retroactive replay + factor-by-factor breakdown) + rigor_pass.py (DSR + BH-FDR + cluster bootstrap + Newey-West HAC) full run + cross-LLM 2/3 부호 확인
- Day 21: **Phase 1 EOD 평가** (trigger #1 forward CAR / #2 Asness-FP incremental / #3 2025 unwind retroactive / #7 final n) + outcome 분기 (PASS → SSRN 8-12p / writeup-only freeze (#2 OR #3 fire) / ABANDONED (#1, #4-#7 fire))

### 3.2 Phase 1 abandon trigger (4-cat 각 ≥1)
1. [Mechanism] cross-section forward CAR t < 2.0 Bonferroni-10 OR Sharpe < 0.4 → ABANDONED
2. [Mechanism] **Asness-FP 흡수 risk gate**: incremental Sharpe Δ < 0.3 → **writeup-only freeze (full kill 아님)**
3. [Mechanism] **2025 Aug unwind retroactive validation gate**: factor-by-factor R² < 0.3 → **writeup-only freeze (full kill 아님)**
4. [Mechanism] cross-LLM 2/3 부호 + 통계 미달 → ABANDONED
5. [Resource] Day 21 EOD 미확정 → ABANDONED (extension 금지)
6. [Resource] Phase 0+1 합산 OpenRouter > $30 → 즉시 freeze
7. [Data-validity] final analyzable < 80,000 firm-quarter (Gate H required n_min 78,000) → power 부족, writeup-only
8. [Product-market] mailbox channel signal → orthogonality test 후 결정

## 4. Resumability spec

- `data/manifest_global.json` (phase / current task / last_synced)
- `data/manifest_first_fetch.jsonl` (Day 1 5 endpoint × HTTP status × magic bytes)
- `data/manifest_letter_scrape.jsonl` (per fund × period × layer × hash)
- `data/manifest_13f_fetch.jsonl` (per fund × quarter × CIK × accession # × status)
- `data/manifest_factor_exposure.jsonl` (per fund × quarter × factor × loading)
- `data/manifest_classify.jsonl` (3-vendor LLM ensemble request_id / response / model / cost / status)
- `data/manifest_consensus_matrix.json` (N fund × M factor cross-fund consensus snapshot)
- `data/manifest_oracle_kappa.json` (n=20 oracle 5-class Fleiss κ)
- `data/manifest_afp_baseline.jsonl` (Asness-FP quantitative baseline replication)
- `data/manifest_2025_unwind_retroactive.json` (factor-by-factor R² + lag analysis)
- `data/manifest_car.jsonl` (forward CAR per firm-quarter × horizon)
- atomic_io FileLock (shared_utils ticket A)
- Resume entry: `python -m factor_crowding_llm.resume`
- LLM idempotent (request_id = hash of model+prompt+letter_id), RSS scrape idempotent
- Graceful shutdown trigger (token / Ctrl-C / network timeout / OpenRouter < threshold / external 30분+ 차단) → manifest sync + `RESUMABLE.md` (next-action) + exit
- ABANDONED.md vs RESUMABLE.md 구분 (전자 freeze / 후자 재개)

## 5. Self-audit 의무

검증 task 후 self-audit 의무. 양식: `audits/self_audit_<task_name>_<ISO>.md`. 항목:
1. 현재 문제점 inventory (치명도 순)
2. 자체 해결책 강구
3. **48h-kill-gate**:
   - (a) 해결책 없는 문제 있나? Y → kill
   - (b) 해결책 있어도 적용 시 레포 목적 상실? Y → kill (또는 freeze for trigger #2/#3)
   - (c) 해결책 + 목적 유지 + 48h 내 검증 재시도 가능? Y → 적용

## 6. Letter scrape coverage audit + 13F access audit (X1 특수)

**Letter scrape coverage audit** (M1 publish lag + F6 PDF parsing yield 패턴 reuse):
- top 50 fund × 2 letter/y × 5y archive 의 fetched letter count + Wayback fallback yield + AQR/Bridgewater/Two Sigma 별 coverage % + 핵심 letter (AQR Daily Observations / Bridgewater Pure Alpha excerpt / Two Sigma blog) 별도 100% 커버 확인
- Day 5 EOD 측정 의무 (Phase 0 trigger #2)

**13F access audit**:
- top 50 fund × quarterly × 5y 의 fetched filings count + CIK lookup yield + 13F-HR primary doc parse yield + holdings extraction completeness
- T+45 publish lag 측정 (filing accepted vs SEC EDGAR public release) — M1 패턴 reuse
- Day 5 EOD 측정 의무 (Phase 0 trigger #3)

## 7. portfolio-coordination 인프라 mapping

- `shared_utils.atomic_io` (ticket A) → 모든 manifest write
- `shared_utils.openrouter_client` (ticket C) → 3-vendor ensemble dispatch
- `shared_utils.filer_ontology` (ticket B) → fund_name → 13F CIK mapping
- `shared_utils.daemon_capacity_probe` → N/A (daemon-free)
- `shared_utils.rigor_checks` (Z+β2) → DSR / BH-FDR / cluster bootstrap / Newey-West
- `shared_utils.llm_contamination_audit` (Z+β2) → training-cutoff vs 2025 unwind window 감사
- F1 `wayback_fetch.py` / `briefing_parse.py` / `oracle_pilot.py` / `rigor_pass.py` / `cross_section_car.py` / `dashboard.py` lift
- C2 `manifest.py` / `resume.py` lift
- M1 `publish_lag_audit.py` 패턴 lift (13F T+45)
- F6 `pdf_parse_yield_audit.py` 패턴 lift (letter PDF)
- D-q2.2 5-endpoint Day 1 first-fetch 패턴 lift
- mailbox client_id=factor_crowding_llm

## 8. Stop 조건

- token limit 근접 → manifest sync + RESUMABLE.md + stop
- abandon trigger mechanical fire (Phase 0 #1-#7 / Phase 1 #1, #4-#8) → ABANDONED.md + freeze
- **Phase 1 trigger #2 (Asness-FP incremental gate Δ Sharpe < 0.3)** → **writeup-only freeze**
- **Phase 1 trigger #3 (2025 Aug unwind factor-by-factor R² < 0.3)** → **writeup-only freeze**
- self-audit 48h-kill-gate (a) or (b) → ABANDONED + freeze
- Phase 0 → Phase 1 transition (Day 7 6-AND PASS) → 자동 진입 OK
- 외부 30분+ 차단 (AQR/Bridgewater/Two Sigma/13F SEC EDGAR/yfinance/OpenRouter) → manifest sync + RESUMABLE.md + stop
- scoop (arxiv/SSRN/AQR/Bridgewater/Two Sigma 동일 angle paper) → 즉시 ABANDONED.md
- SEC daemon 호출 시도 (단 SEC EDGAR submissions API 직접 OK) → 정합 검토 후 진행

## 9. Inter-Repo Mailbox (Telegram)

QR Scout 멤버 간 Telegram bot 메시지 버스 (2026-05-02 전환). 가입 사유: portfolio-coordination shared_utils + buy-side QR scout weapon (methodology+capacity pod).

- Topic: `factor_crowding_llm` (mapping: `D:/vscode/portfolio-coordination/mailbox/_meta/telegram_config.json`)
- 스키마 + 명령: `D:/vscode/portfolio-coordination/mailbox/SCHEMA.md`
- 자동 감지: SessionStart + UserPromptSubmit hooks → `check-telegram*.sh factor_crowding_llm`
- Migration: `d:/vscode/meta-harness/audits/2026-05-02-telegram-mailbox-migration.md`

수신: `📬 [factor_crowding_llm] Telegram 새 메시지 N건` (응답 도입부 "📬 처리: N건", 0건 생략). 응답 (`--from factor_crowding_llm` 항상 명시): `python D:/vscode/portfolio-coordination/scripts/telegram-send.py <target> --from factor_crowding_llm --reply-to <msg_id> --body <text>` / `--from factor_crowding_llm --react <msg_id> 👍` (봇 허용 emoji ~40, ✅ ❌ 차단). **금지**: secret / .env / API key (Telegram 영구 저장).

## 10. 참고

- reference-validation: `d:/vscode/meta-harness/audits/2026-04-27-factor-crowding-reference-validation.md`
- portfolio-research-rules Gate A-H: `d:/vscode/meta-harness/docs/portfolio-research-rules.md`
- F1 frozen lessons: `d:/vscode/meta-harness/audits/2026-04-27-fda-adcomm-frozen-postmortem.md`
- C2 lessons: `d:/vscode/meta-harness/audits/2026-04-27-uspto-office-action-llm-killed-postmortem.md`
- D-q2.2 patterns: `d:/vscode/meta-harness/audits/2026-04-27-occ-oi-news-reference-validation.md`
- M1 patterns: `d:/vscode/meta-harness/audits/2026-04-27-usaspending-contract-reference-validation.md`
- F6 patterns: `d:/vscode/meta-harness/audits/2026-04-27-clinicaltrials-amendment-reference-validation.md`
- Y postmortem: `d:/vscode/meta-harness/audits/2026-04-26-activist-intent-llm-killed-postmortem.md`
