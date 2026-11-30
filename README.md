<h1 align="center">🪙 Fundkit</h1>

<p align="center"><strong>Move USDT between your own exchange accounts from an AI chat, with a human approving every send.</strong></p>

<p align="center">
  <a href="#quick-start">Quick start</a> · <a href="#what-you-ask-and-what-you-get">What you get</a> · <a href="#venues-and-hosts">Venues and hosts</a> · <a href="#safety-model">Safety model</a> · <a href="#files">Docs</a>
</p>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "rankSpacing": 26, "nodeSpacing": 22}}}%%
flowchart TB
    ASK(["You · Ask in any language"]):::endpoint
    S{"Credentials connected?"}:::decision
    CHOICE{"One choice<br/>Doppler token (default)<br/>or manual API credentials"}:::human
    TOKEN["Private card · Doppler token<br/>the agent never sees it"]:::human
    MANUAL["Private cards, one value each<br/>API key, API secret<br/>passphrase on OKX, Bitget, KuCoin"]:::human
    K{"Which request?"}:::decision

    subgraph ADDR[" "]
        A1["Read address, network, memo<br/>from your own account"]:::work
        A2["Local QR, decoded back<br/>to the exact address"]:::work
        A3(["Reply<br/>memo first if required<br/>QR, copyable address<br/>exact network"]):::endpoint
        A1 --> A2 --> A3
    end

    subgraph XFER[" "]
        T1["Read both accounts live<br/>balance, fee, minimums, recipient"]:::work
        T2{"Every check passes?"}:::decision
        HOLD(["Hold<br/>exact reason, nothing sent"]):::endpoint
        PLAN["Exact plan in the chat<br/>with an expiry"]:::work
        CARD["One confirmation card<br/>every plan field and its hash"]:::human
        SENT(["Exactly one withdrawal"]):::endpoint
        NONE(["Nothing sent"]):::endpoint
        T1 --> T2
        T2 -->|No| HOLD
        T2 -->|Yes| PLAN --> CARD
        CARD -->|Approve| SENT
        CARD -->|Decline or no answer| NONE
    end

    ASK --> S
    S -->|No| CHOICE
    CHOICE -->|Doppler| TOKEN --> K
    CHOICE -->|Manual| MANUAL --> K
    S -->|Yes| K
    K -->|Deposit address| A1
    K -->|Transfer A → B| T1

    classDef human fill:#e0f2fe,stroke:#0284c7,color:#0c4a6e
    classDef work fill:#f0fdfa,stroke:#0d9488,color:#134e4a
    classDef decision fill:#fff7ed,stroke:#d97706,color:#78350f
    classDef endpoint fill:#f5f3ff,stroke:#8b5cf6,color:#4c1d95
    style ADDR fill:#f8fafc,stroke:#cbd5e1,stroke-dasharray:5 5,color:#64748b
    style XFER fill:#f8fafc,stroke:#cbd5e1,stroke-dasharray:5 5,color:#64748b
```

Fundkit is an Agent Skill ([`SKILL.md`](SKILL.md), plain Markdown) plus an optional helper,
[`bin/fundkit.mjs`](bin/fundkit.mjs). The agent talks to exchanges only through the official
MCP server [`ccxt-mcp@0.1.3`](https://github.com/ccxt/ccxt/tree/master/mcp), pinned with
`ccxt@4.5.85`, the last ccxt release with which the server's `withdraw` still passes network,
fee and memo to the exchange. It works in T3 Code, Claude Code and Codex. The helper (Node 20+,
standard library plus the pinned QR decoder `jsqr@1.4.0`) connects exchange accounts for one
session, from a single Doppler config or from API credentials entered manually in private cards,
and adds two native tools: a verified deposit address with an inline QR, and an
exchange-to-exchange transfer confirmed on one bound card. They serve all eight venues on both
ends: Binance, Bybit, OKX, Bitget, Gate, KuCoin and MEXC from live reads, and WhiteBIT (and Gate as
a source) also from the operator's local evidence file, marked `conditional`
([operator evidence](references/recipients.md#operator-evidence)): each record is bound to one API
key's fingerprint (`fundkit evidence fingerprint <venue>`) and is used only after the operator imports
the file into the session from a terminal (`fundkit evidence import <venue>`). Those are one-time
enrollment facts (entity, contract pins, key rights, WhiteBIT's allowlist setting); every amount is read live, and no transfer asks
for an operator-typed value. A WhiteBIT source's withdrawable USDT is read automatically (main balance
and withdrawable balance, signed in the session) and bounded without any exchange rate
([withdrawable USDT](references/recipients.md#withdrawable-usdt)). Gate and WhiteBIT as
destination run only in a session started with `--allow-provisioning` for that venue
([by venue](references/recipients.md#native-tools-by-venue)).

## What you ask and what you get

Write in any language; the agent replies in yours. The confirmation card's labels are fixed
English, so the agent shows the plan in your language in the chat just before the card opens.

**`Show my Binance USDT deposit address on BSC`**

- the memo first and conspicuously when the network needs one, exactly as given (leading zeros
  kept), with a note that the QR carries only the address;
- the QR inline, generated on the machine and decoded back to the exact address before it is
  shown;
- the address as copyable text, the exact network (`BNB Smart Chain (BEP20)`, Binance id `BSC`)
  and "memo: none" when there is none;
- where and when it was read. Nothing is sent.

**`Move 300 USDT from Bybit to Binance`**

- either a **hold** with the exact reason and nothing sent, never a request to look something up;
- or a **plan**: route, network, amount, fee, what leaves A, B's deposit fee (charged on what
  reaches B's address) and what arrives on B, worked out for each way A may take its fee, the
  recipient and memo read from B's own account, and an expiry. The amount is the withdrawal amount unless
  the request says it is the most that may leave A (`amountType: "debit"`) or the least that
  must arrive on B (`"credit"`);
- into KuCoin, whose reads show no deposit fee, only a source debit is planned: the debit, A's
  fee and the verified route are exact, and KuCoin's fee and the credit are shown as unknown
  ("Комиссия KuCoin неизвестна. Сумма зачисления не подтверждена.") in the plan, on the card and
  in the status; a withdrawal amount or a target credit into KuCoin holds;
- then **one confirmation card** with every plan field, the plan id and its hash. Approve sends
  exactly one withdrawal. Decline, closing the card or no answer sends nothing. A plan is never
  sent twice, whatever is repeated or restarted, and anything after the credit is a separate
  request.

> [!NOTE]
> **Destination minimum: the exchange's own, or unknown. Fundkit sets none.** Some exchanges
> publish no USDT deposit minimum for a chain (Binance on every chain, MEXC, Gate on a
> multi-chain address). Then fundkit says so and recommends an amount, without checking it:
> "Destination deposit minimum unknown. Fundkit recommends depositing at least 1 USDT." That
> line is in the plan message before the confirmation card and on the card itself, and the
> address and QR lookup gives the same advice. Any positive credit after fees is planned,
> 0.5 USDT included, as long as every other read of that exchange is verified and healthy. The
> rule is the same for all eight exchanges, for transfers and for top-ups from any wallet.
> fundkit is USDT only: any other coin is refused. A minimum the exchange publishes, 0
> included, is enforced. A malformed or contradicted one holds
> ([rule](references/deposit-minimum.md)). Every native plan reads both exchanges again before
> the card and after the approval, right before the withdrawal; any change or failed read sends
> nothing ([rechecks](references/recipients.md#native-tools-by-venue)).

## Quick start

Fundkit has two kinds of user. The **operator** installs it once on the machine that runs the
agent and owns the exchange keys (in a Doppler config, or entered by hand when asked). The
**person asking** only chats and approves.

### 1. Operator: install on the T3 Code server

On the server that runs T3 Code, as the user T3 runs as. It needs Node 20+ with npm, and the
`claude` or `codex` CLI that T3 uses:

```bash
git clone https://github.com/pogorelov17/fundkit.git ~/fundkit && cd ~/fundkit
node bin/fundkit.mjs install
```

This pins `ccxt-mcp`, `ccxt` and `jsqr` under `~/.local/share/fundkit/app`, links the skill
`usdt-funding` and registers one MCP server, `fundkit`, for Claude Code (user scope) and Codex
(`--no-claude`, `--no-codex` and `--no-skills` skip a step). Threads that are already running do
not load new servers, so start a new one.

### 2. Operator: one Doppler config (optional)

A Doppler config is the recommended source of exchange keys, and the first option offered. It is
optional: whoever chats can instead enter the missing exchange's API credentials manually in
private cards when asked (step 3). The config holds one account per exchange under exactly two
names, and nothing else:

```text
BINANCE_APIKEY   BINANCE_SECRET
BYBIT_APIKEY     BYBIT_SECRET
GATE_APIKEY      GATE_SECRET
OKX_APIKEY       OKX_SECRET
BITGET_APIKEY    BITGET_SECRET
WHITEBIT_APIKEY  WHITEBIT_SECRET
MEXC_APIKEY      MEXC_SECRET
KUCOIN_APIKEY    KUCOIN_SECRET
```

Only the exchanges you use need entries. The same key serves an exchange as source on one route
and as destination on the reversed one; fundkit enforces the local role (a destination profile
forwards no money move, whatever the key could do). OKX, Bitget and KuCoin also need their API
passphrase, which is not stored in Doppler: it is asked for privately, once per exchange and
session, only when that exchange is needed. Users whose `ccxt-mcp` profiles are already
connected are never asked for Doppler. Data flow, roles and limits:
[scheme D](references/security.md#scheme-d-session-only-doppler-profiles-optional).

### 3. Person asking: open a new T3 chat

Ask in your own words, for example `Show my Binance USDT deposit address on BSC`. If an exchange
the request needs has no credentials yet, T3 first asks **one question** in your language, with
two options:

1. **Doppler Service Token** (first, the default): **one private card** for a read-only Doppler
   service token. fundkit then reads only the needed exchanges' two names from that config.
2. **Enter exchange API credentials manually**: one private card per value, only for the
   exchanges that are missing, in this order: API key, API secret, and the API passphrase for
   OKX, Bitget and KuCoin only. Doppler is not used at all.

Each value goes straight to fundkit on that machine; the agent never sees it, you run no command
and say nothing in the chat, and the same request continues by itself. Cancelling a card or not
answering the question connects nothing. Manually entered credentials belong to that chat only,
stay in memory and last at most 8 hours; a Doppler session lasts 8 hours or until `fundkit
stop`. When the exchanges are already connected, nothing is asked. Depending on its permission
mode, T3 may ask once to allow the fundkit tools.

<details>
<summary><strong>Claude Code or Codex in a terminal</strong></summary>

Install the same way. These hosts have no private secret card, so when a route needs a profile
that is not connected, the agent asks you to run this in a second terminal on that machine and
paste the token at the hidden prompt:

```bash
node ~/fundkit/bin/fundkit.mjs session
```

The same terminal then asks for an OKX, Bitget or KuCoin passphrase when one is needed. To use
one terminal instead of two, `fundkit session --passphrase okx -- claude` asks for the token and
the passphrase first and then starts Claude Code there; a passphrase needed later is entered
with `fundkit passphrase <exchange>` in another terminal. Copyable requests:
[`prompts.md`](references/prompts.md#natural-request-fundkit-installed).

</details>

<details>
<summary><strong>Your own ccxt-mcp profiles, without the helper</strong></summary>

From the repository root, in Claude Code or Codex:

```text
Read SKILL.md and help me plan a USDT transfer.
```

That explicit read is all the skill needs; start every fresh chat or host launch with it,
including the second (B) launch of scheme A. Without exchange servers the agent can explain the
flow but stops before live data. To let it read live data and execute approved writes, the
operator sets up:

1. **Server.** Install the pinned server ([install](references/ccxt-mcp.md#install)) and create
   one `config.json` per account, starting with `"dryRun": true`
   ([venue profiles](references/security.md#venue-profiles): credential fields, variable names
   and key rights for all eight exchanges).
2. **Host.** Register one server per profile and pick a launch scheme. Scheme C keeps each
   account's key in its own `chmod 600` profile file, so exchange A and exchange B are both
   connected in one session
   ([environment contract](references/security.md#environment-contract),
   [host registration](references/security.md#host-registration)).
3. **Check.** Run the [smoke check](references/security.md#smoke-check), then paste a
   [setup prompt](references/prompts.md#setup-and-diagnosis) as the first request.

Automatic skill discovery is host behavior; without `fundkit install` this repository does not
set it up ([loading the skill](references/security.md#loading-the-skill)).

</details>

## Venues and hosts

Fundkit targets eight exchanges: Binance, Bybit, Gate, OKX, Bitget, WhiteBIT, MEXC and KuCoin.
It handles USDT only, on TRC20, BEP20 (BSC), ERC20 and TON; any other coin, USDC included, is
refused. Network data, fees and minimums are read live at request time. Route details per
exchange are in [`exchanges.md`](references/exchanges.md) and
[`recipients.md`](references/recipients.md).

**Flows** ([`SKILL.md`](SKILL.md)), used when you ask for them:

- **Wallet → exchange**, from any compatible wallet (mobile, desktop or hardware). The agent
  picks a network from live data and reads the address and memo from your own account; you
  choose USDT on that network in your wallet, check its contract, enter the address, memo and
  amount, and sign there yourself. The deposit is matched by transaction hash and expected
  credit.
- **Exchange A → exchange B, semi-automatic.** Both accounts in one session; you approve the
  plan with `APPROVE <PLAN-ID>` and `WITHDRAW <PLAN-ID>` and confirm each money move in the
  host's native form, after the operator's one-time
  [setup record](references/security.md#setup-record). Where B publishes no deposit minimum, the
  minimum is [unknown](references/deposit-minimum.md) and the plan carries the 1 USDT
  recommendation, not a check; you may add B's own minimum from its deposit page for that plan
  ([per-plan human-read fact](SKILL.md#per-plan-human-read-facts)). Where B documents no deposit
  fee (KuCoin while its fields are empty), the route holds in these agent procedures (their
  reconciliation needs an expected credit); the native tool plans it from a source debit only. The minimum rule in these
  flows is an agent procedure that has not been re-run as a test.
- **Funding ↔ trading/margin** on one exchange.
- **Hyperliquid**: watch-only margin and position checks by public address.

**Hosts:**

| Host | Credentials (Doppler token, manual API credentials, passphrases) | Money confirmation |
| --- | --- | --- |
| T3 Code | one choice (Doppler first, or manual entry), then one private secret card per value (`request_secret`, file delivery) | one fundkit card per plan |
| Claude Code, Codex | hidden prompt in a private terminal (`fundkit session`) | the host's native MCP form, once the operator has [checked](references/security.md#interactive-native-form) that no hook answers it |

Known host limits: T3 cannot answer ccxt-mcp's own form, so the older `fundkit_write` path fails
closed there and native transfers use the fundkit card instead; two T3 threads cannot hold the
same profile at once (`ALIAS_IN_USE`); with a custom Claude home, register `fundkit` in project
or local settings. Full list:
[T3 Code host limits](references/security.md#t3-code-host-limits).

## Safety model

- **One human approval per send.** A native plan is bound to its exact fields by a hash and an
  expiry and runs on a single-use source profile capped at its amount. The dispatch is journaled
  with an exclusive create before the call, so a repeat, a restart or a timeout never sends
  again, and an unknown outcome is never retried. Documented flows need `APPROVE`, `WITHDRAW`
  and the host's native form for every money move.
- **Secrets stay private.** The Doppler token, manually entered API keys, secrets and
  passphrases, and the OKX, Bitget and KuCoin passphrases are entered only in the host's private
  card or a private terminal, never in the chat, argv, the environment, a file or a log. The
  host's card file is read once by the session and deleted. The session keeps the values in
  memory and drops them when it ends; a manual entry is visible only to the chat that made it.
  Each profile gets only its own exchange's credentials. A wallet seed phrase or private key is
  never asked for and is refused.
- **Recipients come from your account.** Addresses and memos are read from the destination
  account itself and checked for chain and contract, never taken from text pasted into the
  chat. `get_deposit_address` is never called; the Gate and WhiteBIT reads that may create an
  address run only with the operator's provisioning consent.
- **Roles are enforced by fundkit, not by the key.** Deposit-only, source and settlement
  profiles get per-venue method allowlists and a key check before recipient reads and money
  moves. No account UID is bound: the operator's mapping of each exchange to its two Doppler
  names, or to the key entered manually, is trusted.
- **Exchange side.** Use minimal key permissions, an IP allowlist and a withdrawal address
  whitelist ([key permissions](references/security.md#exchange-key-permissions)).
- **Trust model.** The skill assumes a cooperative, trusted host, operator and agent; the hard
  control is the human's answer on the card or form. Host isolation was not verified
  ([trust model](references/security.md#trust-model)).

## Example requests

```text
Show my Binance USDT deposit address on BSC.
Move 15 USDT from Binance to Bybit on BSC.
What happened to transfer FK-XXXXXXXX?
Check which exchange profiles are connected and what they are allowed to do.
I want to top up Bybit with 150 USDT from my own wallet. Which network fits and what should I check before sending?
Make a plan: 300 USDT must arrive on Bybit (UTA) from OKX (trading account), keep a 100 USDT margin reserve on OKX.
Move 50 USDT from main to trade on KuCoin. Plan first.
How much free margin and which positions are on Hyperliquid for address 0x…?
The last withdrawal is stuck. Reconcile what actually happened without repeating anything.
```

More, including setup and diagnosis prompts: [`prompts.md`](references/prompts.md).

## Files

| File | Contents |
| --- | --- |
| [`SKILL.md`](SKILL.md) | agent rules and scenarios |
| [`references/deposit-minimum.md`](references/deposit-minimum.md) | the USDT destination deposit minimum on every venue: the venue's own value enforced, or unknown with a non-binding 1 USDT recommendation; holds, scope (USDT only), native tools, recheck |
| [`references/security.md`](references/security.md) | environment contract, host registration, Doppler session, the T3 Code credentials choice, manual entry, secret cards and host limits, loading the skill, smoke check, key permissions |
| [`references/recipients.md`](references/recipients.md) | native recipient reads (address, memo, landing wallet), deposit fee and minimum sources and hard limits per venue |
| [`references/exchanges.md`](references/exchanges.md) | wallets, network data, outbound withdraw table, amount steps, account modes |
| [`references/ccxt-mcp.md`](references/ccxt-mcp.md) | pins, tool schemas, approval gates, journal, limitations, verification |
| [`references/prompts.md`](references/prompts.md) | copyable prompts for setup, diagnosis, read-only checks and planning |
| [`bin/fundkit.mjs`](bin/fundkit.mjs), [`lib/`](lib/) | optional helper: `install`, `session`, `unlock`, `passphrase`, `status`, `stop` and the `fundkit` MCP server (credentials choice and secret cards in [`lib/secret-step.mjs`](lib/secret-step.mjs), manual sets in [`lib/session/vault.mjs`](lib/session/vault.mjs)); role allowlists in [`lib/policy.mjs`](lib/policy.mjs), native flows in [`lib/broker/native.mjs`](lib/broker/native.mjs), venue reads in [`lib/venues/`](lib/venues/), QR in [`lib/qr/`](lib/qr/) |
| [`tests/`](tests/) | offline tests: mock Doppler, pseudo-terminals, a simulated T3 host, synthetic and pinned ccxt-mcp |

## Verification and limits

The automated tests run offline, with synthetic exchange responses, a mock Doppler and a host
that answers cards the way T3 Code 0.1.11 does, as read from its runtime. The pinned ccxt-mcp
also runs with no network (`unshare -rn`) behind a recorder that refuses every write. On the
operator's real T3 Code host, T3 retrieved a verified USDT BEP20 deposit address and returned
its QR for Binance and for Bybit. Live transfer attempts there stopped at preflight holds: no
confirmation card has been shown on real T3, no live send or credit has been confirmed, and no
phone scan of the QR has been done. The credentials choice and the manual entry cards have run
only against the simulated T3 host, not yet on real T3 Code. Offline,
[`tests/test_native.py`](tests/test_native.py) and [`tests/test_manual.py`](tests/test_manual.py)
cover the credentials choice, manual entry, the secret-file handoff, the verified QR, the
destination minimum and the plan card with a fake ccxt-mcp and a T3-shaped host, and
[`tests/test_venues.py`](tests/test_venues.py) every venue's address on four chains and all 56
directed pairs, with negative cases per venue; the runs against the pinned ccxt-mcp and the documented flows
are in [`ccxt-mcp.md`](references/ccxt-mcp.md#verification).

Not verified beyond those address reads: real accounts, modes, available amounts, fee models,
exchange responses with a real key and actual transfers. A route that settles in the fixtures
does not show that a real route is ready, and network flags and fees are visible only with a key
on most exchanges, so plans are built from live data at request time. Hard limits per venue are in
[`recipients.md`](references/recipients.md#status-by-destination-venue). The skill gives no
execution guarantees. Use it at your own risk and start with `dryRun`.

Development checks: `npm ci`, then `npm run check` (Prettier, ESLint, `node --check`),
`ruff format --check tests && ruff check tests` (ruff 0.14.5) and `npm test`.
