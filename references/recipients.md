# Native recipient reads: deposit address and memo from the operator's own account

How the agent reads a verified USDT recipient (address, memo, chain, landing wallet) from the
operator's own exchange account through ccxt-mcp, so nobody copies an address by hand. Used by
[SKILL.md, Scenario 1](../SKILL.md#scenario-1-wallet--exchange-manual-send) (a top-up from any compatible wallet) and
[Scenario 2](../SKILL.md#scenario-2-exchange-a--exchange-b-semi-automatic). The exchange UI
stays an option the user may choose. It is never a required step on a path marked native below.

Every row was exercised offline only: ccxt-mcp 0.1.3 and ccxt 4.5.85, synthetic keys, `unshare -rn`
and a fixture transport ([verification](ccxt-mcp.md#verification)). The fixture responses follow
each venue's published API reference and ccxt's parsers. None was captured from a live account, and
no real key was used. Readiness for a real account is not established by these tests.

## Status by destination venue

`d` is B's deposit fee and `min` B's deposit minimum ([2.3](../SKILL.md#23-debit-withdraw-amount-and-credit)).
Where B's healthy lookup publishes no applicable `min` (marked "unknown" below), `min` is
[unknown](deposit-minimum.md): Fundkit sets no minimum of its own, any positive conservative
credit qualifies, and the plan or sheet says `Destination deposit minimum unknown. Fundkit
recommends depositing at least 1 USDT.` (advice, never a check). A published `min` is enforced
on the conservative credit, inclusive. A `min` field that is present but not an exact decimal,
or contrary evidence, holds. "Native" means the agent reads every recipient field itself (the read still relies on the
profile's setup-record lines: [prerequisites by route](#prerequisites-by-route)). "Hold" means
the route needs a fact that no live field or official source supplies, so the agent stops. For
B's minimum or deposit fee the user may choose to supply that one value as a
[per-plan human-read fact](../SKILL.md#per-plan-human-read-facts). A field counts only if the venue documents it, or if the
live field's own name states its meaning (basis "live field"). The agent never derives a field
from another field or from the address format. A source must be specific to the account's
entity: a value documented for one entity of a venue (for example Binance TH) does not establish
it for another (Binance.com).

| Destination | Recipient read | Key scope (no UID binding) | `d` | `min` | Status |
|---|---|---|---|---|---|
| Bybit | [SKILL.md flow](../SKILL.md#bybit-deposit-address) | `query-api`: `readOnly`, `permissions`, `isMaster` | 0, [Bybit fees page](https://www.bybit.com/en/help-center/article/Bybit-Fees-You-Need-to-Know) | `depositMin`; absent: unknown | native; `batchReleaseLimit` must be `"-1"` ([cap](#bybit-inbound-cap)) |
| OKX | currency-wide list, filtered to `ccy`, chain and `selected`, then exactly one | `account/config`: `perm`, `label`, `ip` | 0, [OKX help](https://www.okx.com/en-eu/help/do-i-need-to-pay-fees-for-deposit-and-withdrawal): no fee on deposits above the minimum | `minDep` from the raw currency rows; absent: unknown | native |
| Bitget (classic) | raw funds-gated address read alone, with the live chain id | `spot/account/info`: `authorities`, `ips` | 0, [Bitget article](https://www.bitget.com/support/articles/12560603820706): "Bitget does not charge any fees for deposits." | `minDepositAmount`; absent: unknown | native on all four, BEP20 included ([Bitget](#bitget)); UTA: hold |
| Binance | default row of the address list | `apiRestrictions` flags | 0, [Binance fee page](https://www.binance.com/en/fee/cryptoFee): "Binance does not charge deposit fees." | none published (`depositDust` is not described in Binance's reference, only an example value, so it is never the minimum; unreadable holds, and a credit at or below a readable value is contrary evidence): unknown | native; `min` unknown |
| MEXC | raw funds-gated address list alone, rows matched by the config row's `network` string | `account` proves only that the key signs; key rights and IP allowlist from the setup record (`canWithdraw` is an account flag) | 0, [MEXC Learn, 2026-10-20](https://www.mexc.com/learn/article/mexc-fees-explained-complete-trading-futures-withdrawal-fees-guide/1): "MEXC does not charge to receive crypto deposits" (a venue article, not a fee schedule) | no API field (`depositTips` is free text): unknown | native; `min` unknown |
| KuCoin (classic) | v3 address list | `user/api-key`: `permission`, `isMaster` | live `depositFeeRate` × amount when it is a decimal and `depositTierFee` is empty; absent (both empty, as on the live read of 2026-11-25), a tier fee (undocumented semantics) or a non-decimal: unknown. KuCoin's fee pages say part of their content is outdated, and no entity-specific deposit-fee statement was found | `depositMinSize`; `null` (KuCoin's unset value) or absent: unknown | address native; `d` hold while the fields are empty; UTA: hold |
| WhiteBIT | address object for the requested network (may provision, [below](#provisioning-reads)) | none in ccxt 4.5.85 | `required.fixedFee` (a nonzero `required.flexFee` holds) in the same response | `required.minAmount`, equal to the fee row's `deposit.min_amount` when both exist; absent: unknown | conditional: the native tools read the address, memo, fees and minimum, and take the contract pin and the entity line from the operator's [evidence file](#operator-evidence) (EEA and Turkey hold); without them: hold |
| Gate | `multichain_addresses` row (may provision, [below](#provisioning-reads)) | `account/detail`: `ip_whitelist`, `key.mode` (no permission fields) | `withdraw_status.deposit`, documented as "Deposit fee" (currency-level; there is no per-chain deposit-fee field) | top-level `min_deposit_amount` counts only when the unfiltered list has exactly one row, for the chosen chain, eligible ([Gate](#gate)); otherwise unknown (a credit below a currency-level value is contrary evidence) | native; `min` unknown unless single-chain |

Network ids for Bitget, KuCoin, Gate and WhiteBIT were also compared with their keyless public
endpoints on 2026-11-25. Fee and policy pages were checked on the same day. The sheet or plan names the page as the source of
`d`. If a live field, or a page the user chose to check, shows another value, `d` is unknown. A
credit that differs from the expected `C` holds the route ([2.7](../SKILL.md#27-reconciliation)).

## Prerequisites by route

What a read or a route relies on besides live fields, in three classes. The classes overlap:
one route can use all three.

| Class | When | What |
|---|---|---|
| Common setup | once; every API route and every recipient read | one [setup-record](security.md#setup-record) line per registration (registration, alias, exchange, environment, `configPath`, `journal`, role); for every money-moving registration also the interactive-form line |
| Venue-specific setup | once; only the routes that touch that venue | whitelist entry in the setup record (sources other than Binance and Gate); [entity line](exchanges.md#entity-lines) (Binance, Bybit, OKX sources; WhiteBIT either side, for the native tools in its [evidence file](#operator-evidence)); key rights or IP line where no read shows them (key rights: Gate and WhiteBIT, for the native tools in their evidence files; IP: MEXC, WhiteBIT); provisioning consent (Gate, WhiteBIT as B: `--allow-provisioning`); WhiteBIT contract pin (evidence file) |
| Per-plan fact | only if the user opts in, for one plan | B's deposit minimum or fee read on B's deposit page ([rule](../SKILL.md#per-plan-human-read-facts)) |

**Route outcomes on the current venue set are not measured.** The eight venues give 56 directed
USDT pairs. The documented flows for them are agent procedures that have not been run as a test
on this set or under the [current minimum rule](deposit-minimum.md), so no count of settling or
holding routes is claimed, and none of the rules below shows that a real route is ready. By the
rules (not a measured result):

- Every API route uses the common setup and, depending on the venues, venue-specific facts; none
  runs on live fields alone.
- WhiteBIT as source is planned only with a fresh withdrawable line in the operator's
  [evidence file](#operator-evidence) that shows nothing held back (WhiteBIT's withdrawable-balance
  endpoint is not in ccxt 4.5.85, `main_balance` includes held deposits, and the account-wide
  `availableBalanceStable` is a stable-coin equivalent, never USDT). Otherwise the route holds with
  `reasons[].manual`: the [manual withdrawal sheet](../SKILL.md#29-manual-withdrawal-in-exchange-as-ui)
  in WhiteBIT's UI, with B's recipient still read natively and B's deposit still matched by hash.
- Into Binance, MEXC and Gate (multi-chain address response) the minimum is unknown: the plan
  carries the 1 USDT recommendation, not a check. Into KuCoin the deposit fee holds the route
  unless the user supplies it as a per-plan human-read fact.
- Network: Bitget sources use TON (Bitget BEP20 outbound holds), Gate sources avoid TON
  (withdrawals disabled in the live public read of 2026-11-25); the rest use BEP20 as the
  cheapest network.

Measured instead: the native tools on offline fixtures for all eight venues
([below](#native-tools-by-venue), [verification](ccxt-mcp.md#verification)), and route planning
with `fundkit_profiles` for all 56 directed pairs, each naming exactly the profiles and the two
Doppler names per exchange ([verification](ccxt-mcp.md#verification)).

## Native tools by venue

What `fundkit_deposit_address` and `fundkit_transfer_prepare` read natively (`lib/venues/`), as
destination B and as source A. Each row applies the venue section below; every listed check holds
with its exact code, and a hold means nothing was sent. Offline only: synthetic fixtures
(`tests/venue_fixtures.py`) shaped after each venue's reference and ccxt 4.5.85's parsers, plus the
pinned ccxt-mcp 0.1.3 / ccxt 4.5.85 for the reads and the withdrawal it builds
(`tests/test_real_ccxt_mcp.py`, `RealVenueTests`). Not checked against a live account.

| Venue | As destination (recipient, deposit facts) | As source (withdrawal facts, args) |
|---|---|---|
| Binance, Bybit | unchanged ([Binance](#binance), [Bybit](#bybit)) | unchanged |
| OKX | key check `perm` has `read_only`; `asset/currencies` row for the chain (`ccy` USDT, full `ctAddr`, `canDep`, empty `depQuotaFixed`, else `INBOUND_CAP`); gated `fetchDepositAddress` and raw `asset/deposit-address`: no row for another `ccy`, exactly one `selected` row for the chain, `ctAddr` suffix, one memo field (`tag`/`memo`/`pmtId`/`addrEx.comment`), equal in both reads; `min` `minDep`, `d` 0 | `perm` has `withdraw`; `canWd`, exact `fee`, empty or zero `burningFeeRate`, `minWd`, `maxWd` and the remaining 24 h `wdQuota` (USD, counted as USDT), step from `wdTickSz`; funding `fetchBalance`; `params {"fee": "<f>"}` |
| Bitget (classic) | account mode: GET `/api/v3/account/settings` answering means a unified account (`ACCOUNT_MODE_UNSUPPORTED`); an exchange error answer means classic, as ccxt itself reads it; a transport error holds (`ACCOUNT_MODE_UNREADABLE`); coin row chain (contract, `rechargeable`, `needTag`); raw `spot/wallet/deposit-address` with the live id (`BEP20`), `coin` USDT, `chain` equal, `tag` present; `min` `minDepositAmount`, `d` 0 | key `authorities` must contain `wwow` (the classic withdrawal permission; a list without it: `SOURCE_KEY_CANNOT_WITHDRAW`, no list: `SOURCE_KEY_RIGHT_UNKNOWN`); same mode read; BEP20 holds (`OUTBOUND_CHAIN_UNVERIFIED`: ccxt sends `chain=BSC`); `withdrawable`, `extraWithdrawFee` 0, `withdrawFee`, `minWithdrawAmount`, step from `withdrawMinScale` and `withdrawStep`; spot balance; `params {"uta": false}` |
| Gate | provisioning read (`--allow-provisioning gate` on the session, else `PROVISIONING_NOT_AUTHORIZED` before the address read); `currency_chains` row (contract, `is_disabled`/`is_deposit_disabled` 0, `is_tag`); `deposit_address` `currency` USDT, exactly one row for the chain, eligible, `payment_id` present; ccxt's read must agree, or fail only because another entry failed; `d` `withdraw_status.deposit` (missing: `DEPOSIT_FEE_UNKNOWN`); `min` [as above](#gate) | the key read has no permission fields, so the withdrawal right is the `key` line of the operator's [evidence file](#operator-evidence), in the record bound to this key whose `binding.account.id` is the `user_id` this key check shows (`readiness: conditional`; missing, stale, unsafe, not imported, bound to another key or another user ID: `SOURCE_KEY_RIGHT_UNKNOWN`, with `evidence` naming why; `withdraw: false`: `SOURCE_KEY_CANNOT_WITHDRAW`); `is_withdraw_disabled` 0 (TON: 1 in the live shape), `withdraw_fix_on_chains`, `withdraw_percent_on_chains` 0%, the larger minimum, `withdraw_eachtime_limit` and `withdraw_day_limit_remain`, step 0.0001 and the chain `decimal`; spot balance |
| KuCoin (classic) | account mode `selfAccountMode` must be `CLASSIC` (`utaPrivateGetAccountMode`); key `permission` has `General`; v3 currency chain (contract, `isDepositEnabled`, `needTag`); v3 address: exactly one row, `chainId`, `currency` USDT, full contract, `expirationDate` 0, `memo` present; `min` `depositMinSize` (`null`: unknown); `d` = `depositFeeRate` × amount only with a decimal rate and an empty `depositTierFee`, else `DEPOSIT_FEE_UNKNOWN` (the live shape of 2026-11-25 has both `null`, so routes into KuCoin hold there; the address is still shown) | mode `CLASSIC`; `permission` has `Withdrawal`; `isWithdrawEnabled`, `withdrawFeeRate` 0, `withdrawalMinFee`, `withdrawalMinSize`, `maxWithdraw`, step from `withdrawPrecision`; main balance |
| MEXC | config row by `netWork` (`TRX`, `BSC`, `ETH`, `TONCOIN`; a long id is no row), its `network` string, `contract`, `depositEnable`; raw `capital/deposit/address` asked for that string: every row `coin` USDT and that `network`, exactly one; `memo: null` means none on TRC20, BEP20 and ERC20, TON needs a nonempty memo; `min` unknown, `d` 0 | key right from GET `/api/v3/apiKeyInfo` (`spotPrivateGetApiKeyInfo`): the session adds this profile's own `accessKey`, the answer's `apikey` must be that key (it arrives redacted, `[redacted:apiKey]`), and its `permissions` must contain `SPOT_WITHDRAW_WRITE`; a list without it or the account flag `canWithdraw: false` holds `SOURCE_KEY_CANNOT_WITHDRAW`; a failed, foreign or permission-less answer `SOURCE_KEY_RIGHT_UNKNOWN`; `withdrawEnable`, `withdrawFee`, `withdrawMin`, `withdrawMax`, step `withdrawIntegerMultiple` (`null`: `SOURCE_FIELDS`); spot balance |
| WhiteBIT (conditional) | [evidence file](#operator-evidence) first, before credentials and before the address read: entity `WhiteBIT.com` outside the EEA and Turkey, a fresh `deposit` contract pin for the network equal to the reference contract; public `assets` (`can_deposit`, `networks.deposits`, `is_memo`) and `fee` row `USDT (<NET>)` (`ticker`, `is_depositable`); provisioning read `fetchDepositAddress {network}` (`--allow-provisioning whitebit`): `account.address`, `account.memo` (TON, or `is_memo: true`: required), unified and raw equal; `d` `required.fixedFee` (nonzero `flexFee`: `DEPOSIT_FEE_UNKNOWN`), `required.maxAmount` 0, `min` `required.minAmount` | evidence (the record bound to this key and role, from a file the operator imported): entity, a fresh `withdraw` contract pin, `key.withdraw: true`, `addressAllowlist` (on: the recipient, memo and network must be listed), `withdrawLimit` (USDT or `none`), WhiteBIT's withdrawable-balance response at most 30 minutes old; `can_withdraw`, `networks.withdraws`, `is_withdrawal` and `is_api_withdrawal`, `withdraw.fixed` (nonzero `flex`: `FEE_NOT_EXACT`), `min_amount`, `max_amount` (0: none), step from `currency_precision`; main balance `fetchBalance {account: main}`; available = min(`assets.USDT`, main) only when `lockedBalanceStable` is 0 and `availableBalanceStable` equals `totalBalanceStable`, otherwise `WITHDRAWABLE_ACCOUNT_CAP_UNRESOLVED` with the manual route ([withdrawable line](#withdrawable-line)); fee model `included` (ccxt sends the gross `/main-account/withdraw`); `params {"uniqueId": "fundkit<plan id>"}`, reconciled read-only by that id |

A source's withdrawal right is read on every prepare and again on the plan profile right before the
withdrawal. Only a right shown as granted authorizes either: a right shown as missing holds
`SOURCE_KEY_CANNOT_WITHDRAW`, and a right that is not shown (no field, a failed or foreign read, a
missing or stale evidence line) holds `SOURCE_KEY_RIGHT_UNKNOWN`. Every withdrawal fee model on the
new venues except WhiteBIT is `unconfirmed`, so the conservative credit subtracts the fee; WhiteBIT's
is `included` (the fee comes out of the amount).

**Documented versus tested key rights.** Bitget's and MEXC's rules above follow their documented
fields; no live key of either was tested. Bitget: GET `/api/v2/spot/account/info` on a classic
account lists `authorities`, and `wwow` is the withdrawal permission; on a unified (UTA) account the
permission is named `withdraw`, but UTA accounts hold before this (`ACCOUNT_MODE_UNSUPPORTED`), so
fundkit never reads it. MEXC: GET `/api/v3/apiKeyInfo` for the profile's own `accessKey` must answer
for that key (`apikey`) with `SPOT_WITHDRAW_WRITE` in `permissions`. The fixtures follow those
documented shapes; a live answer that differs (another code, a redaction fundkit does not expect)
holds `SOURCE_KEY_RIGHT_UNKNOWN`, never grants.

**Readiness.** A verified address answer says `verification`, a ready plan `readiness`: `native`
when every fact is a live venue field, `conditional` when any fact is [operator
evidence](#operator-evidence) (WhiteBIT on either end; Gate as source). `conditions[]` lists each
such fact with its source, time, maximum age, digest and the key fingerprint it is bound to
(`boundTo`, with `identity` `verified` on Gate and `operator-stated` on WhiteBIT); the agent shows them
before the card, the card lists them, and before the withdrawal each must still be in the record bound
to the same key, unchanged, in a file still imported and inside its maximum age
(`OPERATOR_EVIDENCE_CHANGED`, `_STALE`, `_BINDING_MISMATCH`, `_NOT_IMPORTED`; nothing is sent). A
source key rotated after the prepare sends nothing (`CREDENTIALS_CHANGED`).

Offline outcome, measured with synthetic fixtures through `fundkit_transfer_prepare` (all 56 directed
pairs, 25 USDT, no network given) in one operator session with the three passphrases and
`--allow-provisioning gate,whitebit` (`tests/test_evidence_binding.py`, `ScenarioMatrixTests`).
`ready` is native, `conditional` is ready on operator evidence, `manual` is a hold that offers
WhiteBIT's own withdrawal form, `held` is any other hold. The 36 pairs that touch neither WhiteBIT
nor a Gate source are `ready` in every scenario.

| Scenario | ready | conditional | manual | held | holds |
|---|---|---|---|---|---|
| no evidence files | 36 | 0 | 0 | 20 | WhiteBIT pairs `OPERATOR_EVIDENCE_MISSING` before credentials (14); Gate sources `SOURCE_KEY_RIGHT_UNKNOWN` (6) |
| evidence files written, not imported | 36 | 0 | 0 | 20 | into WhiteBIT `OPERATOR_EVIDENCE_NOT_IMPORTED`; WhiteBIT and Gate sources `SOURCE_KEY_RIGHT_UNKNOWN` with `evidence: OPERATOR_EVIDENCE_NOT_IMPORTED` |
| imported; WhiteBIT withdrawable line = WhiteBIT's documented example response | 36 | 13 | 7 | 0 | every WhiteBIT source: `WITHDRAWABLE_ACCOUNT_CAP_UNRESOLVED` with `manual` |
| imported; WhiteBIT line with nothing held back (`lockedBalanceStable` 0) | 36 | 20 | 0 | 0 | none |
| account B's keys (WhiteBIT, Gate) with account A's evidence | 36 | 0 | 0 | 20 | into WhiteBIT `OPERATOR_EVIDENCE_BINDING_MISMATCH`; sources `SOURCE_KEY_RIGHT_UNKNOWN` with that `evidence` |

`fundkit_deposit_address` verifies all four chains on all eight venues (32 of 32; WhiteBIT
`conditional`, the rest `native`) when the WhiteBIT file is imported and bound to the key. These are
synthetic fixtures: no route is shown production-ready by them. In particular, a real WhiteBIT
account with deposits still held back holds as a source (the documented example does), and the
eligible case rests on the reading of WhiteBIT's field definitions given
[below](#withdrawable-line). In a session started from a card (no provisioning consent), routes into
Gate and WhiteBIT hold `PROVISIONING_NOT_AUTHORIZED`.

Recipient reads (Scenario 1, 8 venues × 4 networks) rely on the profile's registration line, and
on Gate, MEXC and WhiteBIT also on the key-rights line (MEXC and WhiteBIT also the IP line; Gate
and WhiteBIT provisioning consent; WhiteBIT the contract pin and the entity line). Their outcome on
the current venue set is not measured outside the native tools.

## Operator evidence

Facts that no venue API (or no read in ccxt 4.5.85) shows, which the native tools take from a file
the operator keeps locally: `~/.config/fundkit/evidence/<venue>.json` (`FUNDKIT_CONFIG_DIR`
moves it), format version 2. The operator writes it with an editor, outside the chat; no fundkit
tool accepts these facts as arguments or writes the file, and the agent never writes, edits, creates
or imports it. It must be a regular file (not a symlink) owned by the operator with mode `600`, in a
directory only the operator can write; otherwise `OPERATOR_EVIDENCE_UNSAFE`. A missing file is
`OPERATOR_EVIDENCE_MISSING`, a malformed one `OPERATOR_EVIDENCE_INVALID`. Every fact names where
the operator read it (`source`) and when, as a UTC timestamp; an older fact than its maximum age is
`OPERATOR_EVIDENCE_STALE`, a future one invalid. Each fact a plan uses is bound into it by digest.

### Binding to the connected key

Each account has its own record in `accounts[]`, and each record a `binding`:

| Field | Meaning | Where the operator gets it |
|---|---|---|
| `keyFingerprint` | `fk1:` and 32 hex digits: the first 128 bits of SHA-256 over `fundkit key fingerprint v1`, the exchange and the API key (never the secret or passphrase). Not secret; the same key always gives the same value, a rotated or another key another one | `fundkit evidence fingerprint <venue>` in a terminal while the session holds the key: the session computes it from the Doppler value or the manual set it actually holds, and from each running profile |
| `roles` | the roles the record may serve: `source` (withdrawals from the venue), `deposit-only` (deposits to it) | the operator's choice |
| `account.platform` | the account's platform; WhiteBIT: exactly `WhiteBIT.com` | the venue's account page |
| `account.id` | Gate: required, the Gate user ID (UID). The session compares it with the `user_id` that Gate's own key check (`GET /account/detail`) answers for this key, so it is a verified identity. WhiteBIT: optional and not checked (ccxt 4.5.85 has no WhiteBIT account read) | Gate: the UID on the Gate account page |
| `account.label`, `source`, `boundAt` | the operator's own notes | |

The session daemon, which holds the keys, picks the record: the one whose `keyFingerprint` is the
connected profile's key, whose `roles` include the profile's role and, on Gate, whose `account.id` is
the user ID its key check showed. The broker never picks or trusts a record itself. No record for the
key holds `OPERATOR_EVIDENCE_BINDING_MISMATCH` (the answer names the connected key's fingerprint and
the bound ones); another role, platform or Gate user ID holds `OPERATOR_EVIDENCE_SCOPE`. So account
B's key never uses account A's rights, jurisdiction, limits, allowlist, withdrawable line or
contract pins, and a rotated key uses nothing until the operator binds it.

**Rotation.** After an API key is rotated (or the Doppler config points at another account), the
operator reads that account's facts again for the new key, sets the record's `keyFingerprint` to the
new fingerprint (or adds a record for another account) and imports the file again. A plan prepared
with the old key is never sent with the new one: the plan profile's key must have the fingerprint
the plan was prepared with (`CREDENTIALS_CHANGED`), and the recipient's evidence must still be bound
to the key the recipient was read with.

**Legacy files.** A version 1 file (facts at the top level, bound to no key, as round 4 of this
change documented it) holds `OPERATOR_EVIDENCE_UNBOUND` and cannot be imported. To migrate: run
`fundkit evidence fingerprint <venue>`, move the facts into `accounts[0]` with a `binding`, set
`version` to 2, replace a round-4 withdrawable line with WhiteBIT's response ([below](#withdrawable-line)),
and import the file.

### Import into the session

A file is evidence only in a session the operator imported that exact file into:

```sh
fundkit evidence fingerprint whitebit   # the fingerprints of the keys this session holds
fundkit evidence import whitebit        # shows each record and the file's sha256; type its code
fundkit evidence status                 # what this session imported
```

`fundkit evidence import` must run in an interactive terminal (the code is read from the terminal,
never from stdin, argv or the environment). It shows every record (its key fingerprint, whether the
session holds that key now, roles, account, and the source and time of each section) and the file's
SHA-256, and imports only after the operator types the first 8 hex digits of that digest. The session
then trusts exactly those bytes until it ends. A file changed after its import (by anyone) holds
`OPERATOR_EVIDENCE_NOT_IMPORTED` until it is imported again; a new session starts with nothing
imported. The session refuses an import from a host broker (an MCP client attached to it), and no
MCP tool imports.

What this does not stop: anything running as the operator's own OS user with a terminal can do what
the operator can (run `fundkit evidence import`, or speak the session's control protocol). The import
step makes trust an explicit, visible operator action per session, and keeps an agent working through
the fundkit tools from vouching for a file; it is not a boundary against a process that already has
the operator's shell.

### Sections of a record

| Section | Venues | Fields | Exact source for the operator | Max age |
|---|---|---|---|---|
| `entity` | WhiteBIT, both directions | `name` exactly `WhiteBIT.com`, `jurisdiction` ISO 3166-1 alpha-2 outside the EEA (EU, IS, LI, NO) and TR, `source`, `checkedAt` | WhiteBIT's account verification (KYC) page for the platform and country; the compliance rule is WhiteBIT's compliance page | 90 days |
| `contracts[]` | WhiteBIT | one per `network` (`TRC20`, `BEP20`, `ERC20`, `TON`) and `direction` (`deposit`, `withdraw`): `contract` (must be the reference contract; the counterparty venue's own API must publish the same one on every route), `explorer` (the https page it was read on, which names the contract), `source`, `pinnedAt` | WhiteBIT's balances page, the chain icon next to the ticker, which opens the network's explorer (help articles [16546110583965](https://help.whitebit.com/hc/en-gb/articles/16546110583965) and [14857492129821](https://help.whitebit.com/hc/en-gb/articles/14857492129821): "check the network browser of each individual coin by clicking on the chain icon next to the ticker on the balances page") | 90 days |
| `key` | Gate and WhiteBIT as source | `withdraw` (`true` or `false`), `source`, `checkedAt`; WhiteBIT also `addressAllowlist` (`{"enabled": false}` or `{"enabled": true, "entries": [{"network", "address", "memo"}]}`) and `withdrawLimit` (`{"remaining": "<n>", "unit": "USDT"}` or `{"none": true}`) | `withdraw`: the key's permissions on the venue's API key page (WhiteBIT: [whitebit.com/settings/api](https://whitebit.com/settings/api), permission `Withdraw`, per WhiteBIT's [security best practices](https://docs.whitebit.com/best-practices/security)). **Unresolved:** WhiteBIT's published docs describe no per-key withdrawal address allowlist or withdrawal limit, so fundkit has no documented field for `addressAllowlist` or `withdrawLimit`; the operator states what the key settings page shows, and a missing statement holds (`ALLOWLIST_UNKNOWN`, `WITHDRAW_LIMIT_UNKNOWN`) | 30 days |
| `withdrawable` | WhiteBIT as source | `response` (WhiteBIT's answer, unchanged), `source`, `readAt` | the account-authenticated `POST /api/v4/main-account/withdrawable-balance`, signed with the bound key (not in ccxt 4.5.85; WhiteBIT's UI shows no equivalent figures in its documented withdrawal steps) | 30 minutes |

### Withdrawable line

WhiteBIT documents the response of `POST /api/v4/main-account/withdrawable-balance`
([reference](https://docs.whitebit.com/api-reference/account-wallet/withdrawable-balance), read
2026-11-28, no page date) as `totalBalanceStable`, `lockedBalanceStable` and `availableBalanceStable`
(strings, "in a stable-coin equivalent") and `assets` ("Free amount per currency, in that currency's
own units"; a currency with neither a balance nor a hold is omitted). It says: "Two limits apply at
once — the free amount of the currency itself, shown in `assets`, and the free value of the whole
account, shown in `availableBalanceStable`. Whichever is smaller decides."

fundkit never takes the stable-coin equivalent as USDT. So:

- **Qualifies** only when nothing is held back: `lockedBalanceStable` is `0` and
  `availableBalanceStable` equals `totalBalanceStable`. `totalBalanceStable` is the value of the main
  and trade balances, which contain the USDT, so the account-wide figure cannot then be the smaller
  limit, and the USDT limit is `assets.USDT` (USDT units; absent: 0). The available amount is
  `min(assets.USDT, the main balance read now)`, because `assets` also counts the trade balance and
  the API withdraws from the main balance. This reading of the field definitions is fundkit's (no
  WhiteBIT sentence says it in these words); to drop it, make `withdrawable` in
  `lib/venues/evidence.mjs` always hold.
- **Holds** otherwise, `WITHDRAWABLE_ACCOUNT_CAP_UNRESOLVED`, whatever `assets.USDT` says: WhiteBIT's
  own example (`totalBalanceStable` 795.738, `lockedBalanceStable` 247.869, `availableBalanceStable`
  547.869, `assets.USDT` 300) holds. The hold carries `manual`: WhiteBIT's own withdrawal form, as
  [help article 14857492129821](https://help.whitebit.com/hc/en-gb/articles/14857492129821) (updated
  2026-11-13) describes it (Balances > Wallet > Main, USDT, Withdraw, network, fee currency,
  address, amount, fee switch, Continue, e-mail code and 2FA or passkey, History > Withdrawals),
  where WhiteBIT itself decides whether the amount is withdrawable. A missing line
  (`WITHDRAWABLE_NOT_VISIBLE`) carries the same manual route.
- The round-4 shape (`USDT`, `pendingDeposit`, `availableBalanceStable {value, unit}`) is not
  WhiteBIT's and is `OPERATOR_EVIDENCE_INVALID`.

```json
{
  "version": 2,
  "venue": "whitebit",
  "writtenBy": "<operator>",
  "accounts": [
    {
      "binding": {
        "keyFingerprint": "fk1:<32 hex from fundkit evidence fingerprint whitebit>",
        "roles": ["source", "deposit-only"],
        "account": { "platform": "WhiteBIT.com", "label": "<operator's name for it>" },
        "source": "fundkit evidence fingerprint whitebit", "boundAt": "<UTC>"
      },
      "entity": { "name": "WhiteBIT.com", "jurisdiction": "<XX>", "source": "<where checked>", "checkedAt": "<UTC>" },
      "contracts": [
        { "network": "BEP20", "direction": "deposit", "contract": "0x55d398326f99059fF775485246999027B3197955",
          "explorer": "https://bscscan.com/token/0x55d398326f99059fF775485246999027B3197955",
          "source": "WhiteBIT balances page, USDT, network chain icon", "pinnedAt": "<UTC>" }
      ],
      "key": { "withdraw": true, "source": "whitebit.com/settings/api", "checkedAt": "<UTC>",
               "addressAllowlist": { "enabled": false }, "withdrawLimit": { "none": true } },
      "withdrawable": {
        "response": { "totalBalanceStable": "<s>", "lockedBalanceStable": "<s>", "availableBalanceStable": "<s>",
                      "assets": { "USDT": "<s>" } },
        "source": "POST /api/v4/main-account/withdrawable-balance, signed with the bound key", "readAt": "<UTC>"
      }
    }
  ]
}
```

A Gate file holds `version: 2`, `venue: "gate"` and, per account, a `binding` (with `account.id`, the
Gate UID) and the `key` line only. The routes that use a file are `conditional`, never `native`
([readiness](#native-tools-by-venue)).

USDT only: a request for any other coin (USDC included) is refused, never read with these calls
([rule](deposit-minimum.md#scope-policy-versus-support)).

## Common procedure

Use one alias with `"funds": "live"` and a deposit-only key (read permission only) for every
read. ccxt-mcp gates address methods (`/deposit.?address|withdraw.?address|withdrawal.?whitelist/i`)
behind `funds` in both `call_read_method` and `call_implicit_get`. `dryRun` does not stop reads.

**Never call `get_deposit_address`.** When `fetchDepositAddress` fails, it falls back to
`createDepositAddress` on its own (KuCoin, MEXC, WhiteBIT; verified offline). It does that without
a confirmation form and even on a `dryRun` account. Use only the calls in the venue rows. If the
read finds no address, the operator creates one once in the exchange app, and the agent reads again.

1. **Network data** for the venue ([network data sources](exchanges.md#network-data-sources)):
   deposit enabled, minimum, contract, memo-required flag, and any deposit-fee field.
2. **Key check**: the venue's key-metadata read. For a deposit-only profile, require only what
   the read itself needs ([venue profiles](security.md#venue-profiles)) and report every right
   as shown; a write-enabled key is fine, and no separate read-only key is ever requested. The
   operator's mapping of the profile to its account is trusted: never fetch, report, record or
   compare an account UID to bind them, also where the key check's result happens to name one.
3. **Recipient read**: the calls in the venue row. Where the venue has a raw GET, that raw
   row is the address source. ccxt indexes addresses by network and keeps only the last one,
   so duplicates disappear from normalized reads (verified offline on Bybit, OKX, Gate,
   MEXC and KuCoin). How rows are counted depends on the endpoint:
   - **currency-wide** endpoints (OKX, Gate, MEXC) list every chain of the currency.
     First keep only the rows for USDT and the chosen chain (OKX: also `selected: true`; Gate:
     `obtain_failed: 0`), then require **exactly one**. Rows for other chains are normal there.
   - **chain-scoped** endpoints (Bybit `chainType`, Binance `network`, Bitget `chain`, KuCoin
     `chain`) are asked for one chain. Any row for another chain is a wrong row: hold.

   Where a gated normalized read is also made, its address, memo and chain must equal the raw
   row. A row's asset field is compared with USDT only as the venue documents it: Bybit `coin`
   ("Coin"), OKX `ccy` ("Currency"), Bitget `coin` ("Token name") and MEXC `coin` (USDT on every
   network in its example) name the asset. KuCoin's v3 reference lists `currency` without a
   description; it stays compared, as before. Binance's list `coin` is the address space: it
   is checked only where Binance documents its value (`ETH` on EVM networks), and its
   single-address `coin` is not compared ([Binance](#binance-address-space)). Gate and WhiteBIT address rows carry no asset field. On Bitget and MEXC the raw endpoint is itself funds-gated and is used alone, because
   ccxt's normalized read sends or parses the wrong network id there.
4. **Address check** ([below](#address-checks)) and [memo check](#memo-absent-versus-empty).
5. **Show** the address and the memo (or `none`) each in its own code block, copied
   character for character from the source row, with
   `<venue> alias <alias>, read <UTC>, chain <venue chain id>, lands in <wallet or unknown>`.

Hold on any of these: an empty result, several eligible rows, a row for the wrong chain, a failed
[address check](#address-checks), a contract that does not match the
[reference contract](../SKILL.md#chains), a missing, `null` or non-string memo where the network
requires one or the venue returns the field, or any field that differs between the reads. Repeat
step 3 just before OPEN or before the withdrawal. Any change needs a new sheet or plan.

### Address checks

- **EVM** (`BEP20`, `ERC20`): `0x` followed by exactly 40 hex characters. The format does not
  show which EVM chain the address belongs to. The chain comes only from the venue's raw row
  (or, on WhiteBIT, from the request: [WhiteBIT](#whitebit)), never from the address.
- **Tron**: `T` followed by 33 base58 characters that decode to 25 bytes: version byte `0x41`, a
  20-byte account id, and the first 4 bytes of a double SHA-256 over the first 21 bytes
  (base58check). Hold on a checksum mismatch.
- **TON**: the 48-character user-friendly form, in base64url (`-`, `_`) or standard base64
  (`+`, `/`), one alphabet per address; a string that mixes them, or has other characters or
  padding, fails. Copy and whitelist the form the venue's row shows, character for character.
  It decodes to 36 bytes:
  a tag byte, a workchain byte, a 32-byte account id and a CRC16-XMODEM checksum (big-endian)
  over the first 34 bytes. Require a tag byte of `0x11` (bounceable) or `0x51` (non-bounceable),
  workchain `0x00`, and a matching checksum. A tag byte with `0x80` set is a testnet address.
  Workchain `0xff` is the masterchain. Hold on either.

  The agent cannot compute a CRC or a SHA-256 by reading. For TON and Tron addresses it runs
  exactly this command, which reads only its argument and prints `OK` or `FAIL`. This is the only
  program the skill lets the agent run ([rule 1](../SKILL.md#hard-rules)). Any other output, an
  error included, counts as `FAIL`:

  ```bash
  python3 -I -c '
  import base64, hashlib, re, sys
  a = sys.argv[1]; ok = False
  if re.fullmatch(r"T[1-9A-HJ-NP-Za-km-z]{33}", a):
      B = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"; n = 0
      for ch in a: n = n * 58 + B.index(ch)
      r = n.to_bytes(25, "big"); ok = r[0] == 0x41 and hashlib.sha256(hashlib.sha256(r[:21]).digest()).digest()[:4] == r[21:]
  elif re.fullmatch(r"[A-Za-z0-9_-]{48}|[A-Za-z0-9+/]{48}", a):
      r = base64.b64decode(a.replace("-", "+").replace("_", "/"), validate=True); c = 0
      for x in r[:34]:
          c ^= x << 8
          for _ in range(8): c = ((c << 1) ^ 0x1021) & 0xffff if c & 0x8000 else (c << 1) & 0xffff
      ok = len(r) == 36 and r[0] in (0x11, 0x51) and r[1] == 0 and c == int.from_bytes(r[34:], "big")
  print("OK" if ok else "FAIL")
  ' '<address>'
  ```

  | Example | Result |
  |---|---|
  | `EQCxE6mUtQJKFnGfaROTKOt1lZbDiiX1kCixRv7Nw2Id_sDs` (USDT master, bounceable) | `OK` |
  | `UQCxE6mUtQJKFnGfaROTKOt1lZbDiiX1kCixRv7Nw2Id_p0p` (same account, non-bounceable) | `OK` |
  | `EQCxE6mUtQJKFnGfaROTKOt1lZbDiiX1kCixRv7Nw2Id/sDs` (USDT master, standard base64) | `OK` |
  | `EQB5ss754loOqK06QDTi14zN42G/dN_oE-sW_jQ3tgTOS135` (synthetic, `/` mixed with `_` and `-`) | `FAIL`: mixed alphabets |
  | `EQCxE6mUtQJKFnGfaROTKOt1lZbDiiX1kCixRv7Nw2Id_sDt` (last character changed) | `FAIL`: checksum |
  | `kQCxE6mUtQJKFnGfaROTKOt1lZbDiiX1kCixRv7Nw2Id_ntm` (testnet tag `0x91`) | `FAIL`: testnet |
  | `Ef-xE6mUtQJKFnGfaROTKOt1lZbDiiX1kCixRv7Nw2Id_j-k` (workchain −1) | `FAIL`: masterchain |
  | `TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t` (USDT on Tron, contract) | `OK` |
  | `TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6u` (last character changed) | `FAIL`: checksum |

  These are format checks only. The address must still come from the raw row, and it must be the
  deposit address, never the token contracts above.

### Memo: absent versus empty

The memo is checked against the network's published flag (OKX, Bitget, KuCoin `needTag`; Gate
`is_tag`; WhiteBIT `is_memo`). Binance, Bybit and MEXC publish no flag, so
there the address row is the evidence.

- **Venues that put the memo field on every address row**: Binance `tag` (its reference example
  shows `"tag": ""`), Bybit `tagDeposit`, Bitget `tag`, KuCoin `memo`, Gate
  `payment_id`. `""` means none. A **missing** field is an incomplete response and holds, even
  on a chain without memos (verified offline on Binance).
- **Venues that add the field only when the currency needs it**: OKX (`tag`, `memo`, `pmtId` or
  `addrEx`), WhiteBIT (its reference: "Memo if currency requires memo"), MEXC (`memo`). A missing
  field means none when the published flag is false. It holds when the flag is true, on a
  MEXC TON row, which has no flag, and on a WhiteBIT TON address.
- **MEXC `memo: null`.** MEXC's reference and ccxt's parser comment show address rows with
  `"memo": null`. On MEXC TRC20, BEP20 and ERC20, chains without memos, that `null` means none.
  This exception covers only those three MEXC chains. A MEXC TON row with `memo: null` holds.
- **WhiteBIT TON.** WhiteBIT's `USDT.is_memo` is one flag for every USDT network (live `false` on
  2026-11-25), so it cannot show that a TON deposit needs none. TON deposits to a shared exchange
  address need a memo, so a WhiteBIT TON address without `memo` holds `MEMO_REQUIRED_MISSING`
  (fail closed), and a memo WhiteBIT returns is kept exactly.
- On every other venue and chain: `null`, a non-string or a whitespace-only memo holds. A memo required by the
  flag but empty holds. Any nonempty memo is preserved exactly, leading zeros included, also
  where the flag says none is needed (live Bitget TON shows `needTag: false`).

### Provisioning reads

Two venues document their address read as one that can create an address:

- **Gate**: its API reference titles `GET /wallet/deposit_address` "Generate currency deposit
  address".
- **WhiteBIT**: its [reference](https://docs.whitebit.com/api-reference/account-wallet/get-cryptocurrency-deposit-address)
  says the endpoint "creates the address when none exists".

These reads move no funds and only create a deposit address in the operator's own account. The
agent sends them only when the [setup record](security.md#setup-record) says
`provisioning: allowed` for that alias. Without it, the agent holds the route and sends nothing.
Every other venue row here is a plain GET. Whether those venues create an address server-side on
a read is not documented.

## Binance

| Step | Call | Check |
|---|---|---|
| network data | `call_read_method {"exchange":"binance","account":"<alias>","method":"fetchDepositWithdrawFee","args":["USDT"],"includeInfo":true}` | `info.networkList[]`: `network` (`BSC`, `TRX`, `ETH`, `TON`), `depositEnable`, `contractAddress`, `contractAddressUrl` (every network's, for the explorer origin), `withdrawTag` |
| key check | `call_implicit_get {"exchange":"binance","account":"<alias>","method":"sapiGetAccountApiRestrictions"}` | `enableReading: true`; report `enableWithdrawals`, `enableInternalTransfer`, `ipRestrict` and `permitsUniversalTransfer` as shown (a withdrawal-enabled key is fine on a deposit-only profile) |
| gated read | `call_read_method {"exchange":"binance","account":"<alias>","method":"fetchDepositAddress","args":["USDT"],"params":{"network":"<code>"},"includeInfo":true}` | sends only `GET /sapi/v1/capital/deposit/address` with `coin=USDT` and `network=<id>`; unified `network` (derived by ccxt from the explorer `url`) must be the chosen code, and the origin of `info.url` must be the [origin of exactly one](#binance-explorer-origin) `contractAddressUrl` in the whole `networkList`, that of `<id>` |
| raw read | `call_implicit_get {"exchange":"binance","account":"<alias>","method":"sapiGetCapitalDepositAddressList","params":{"coin":"USDT","network":"<id>"}}` | exactly one row with `isDefault: 1`; its `address` and `tag` equal the gated `info`; on `BSC` and `ETH` its `coin` is `ETH` or `USDT` ([address space](#binance-address-space)) |

- Memo: raw `tag`, where `""` means none and a missing `tag` holds ([memo rule](#memo-absent-versus-empty)).
  Binance publishes no deposit memo flag (`withdrawTag` is about withdrawals from Binance), so
  the address row is the evidence ("no published flag").
- Rows with `isDefault: 0` are older addresses of the account and are not eligible. Two rows
  with `isDefault: 1`: hold.
- <a id="binance-address-space"></a>**The list's `coin` is the address space, not the asset.**
  Binance's [capital reference](https://developers.binance.com/docs/wallet/capital) (read
  2026-11-28; the page shows no date) describes the response `coin` of
  `GET /sapi/v1/capital/deposit/address/list`: "coin here means network address space, ETH for
  all EVM-like network". So on `BSC` and `ETH` (BEP20 and ERC20: one shared EVM address) a list
  row must say `ETH`, or `USDT` as rows that name the asset did before; `TRX`, `TONMAIN` or any
  other value there is conflicting data and holds (`WRONG_CHAIN`). A row without `coin` is
  accepted, as before. Binance documents no address-space value for Tron or TON, so `TRC20` and
  `TON` list rows are not compared (a live account showed `TRX` and `TONMAIN`), and the field is
  never mapped to a chain.
- **The single-address `coin` is not documented.** On `GET /sapi/v1/capital/deposit/address`
  the sentence "coin refers to the parent network address format that the address is using"
  describes the `coin` *query parameter*; the response `coin` has only an example value. It is
  compared neither with USDT nor with the list's `coin`.
- USDT rests on the `networkList` row of the USDT currency read (`coin: "USDT"`, the reference
  contract, `depositEnable: true`) and the `coin=USDT` requests; the chain on the
  `network=<id>` requests, the gated unified `network` and the explorer origin (below);
  ownership on the account's own `isDefault: 1` row, with the same `address` and `tag` in both
  reads. (A fundkit revision before these rules compared the list's `coin` with USDT and held
  `WRONG_COIN` on all four chains of a live Binance account.)
- <a id="binance-explorer-origin"></a>**Explorer origin.** ccxt 4.5.85 derives the unified
  `network` from the explorer `url`: it keeps the *last* USDT network whose
  `contractAddressUrl` scheme and host start the url. If two networks shared an explorer
  origin, the unified network would depend on their order in the list. So, besides the unified
  network, the exact origin (scheme, host, port; never the path) of the gated `info.url` must
  equal the origin of exactly one `contractAddressUrl` in the whole USDT `networkList`, and
  that network must be `<id>`. A missing or non-http(s) url holds `BAD_RESPONSE`; no network
  with that origin (a missing `contractAddressUrl` included) holds `NO_ROW`; several hold
  `AMBIGUOUS_ROWS`; another network holds `WRONG_CHAIN` (an `etherscan.io` URL on a `BEP20`
  request, verified offline).
- **Minimum.** ccxt 4.5.85 maps `depositDust` to the deposit minimum. Binance's reference shows
  that field only as an example value and does not say what it means (`withdrawMin` and the
  other fields are named for what they are). A live field without documented meaning is not
  used as a minimum, so Binance publishes none on any chain and `min` is
  [unknown](deposit-minimum.md) (no Fundkit minimum; the 1 USDT recommendation is advice
  only). An unreadable `depositDust` holds (the row is not healthy); a readable one is bound
  into the plan, and a credit at or below it holds as contrary evidence. `busy: true` holds.
  A `depositMin` on the row, if Binance ever supplies one, is enforced instead whatever its
  value; an unreadable one holds. The user may supply the minimum from
  Binance's deposit page as a [per-plan human-read fact](../SKILL.md#per-plan-human-read-facts);
  it then wins. A description in
  another entity's documentation (for example Binance TH) does not apply to a Binance.com
  account.
- Landing wallet: the response has none. Binance's typical deposit wallet is Spot
  ([account mode table](exchanges.md#account-mode-and-available-amount)). In a two-profile
  session the agent locates the credit by reading the wallets (2.8).

## Bybit

[SKILL.md, Bybit deposit address](../SKILL.md#bybit-deposit-address) holds the full flow. The raw
`privateGetV5AssetDepositQueryAddress` does not match ccxt-mcp's gate pattern, so always run the
gated `fetchDepositAddressesByNetwork` first on the same `funds` alias.

### Bybit inbound cap

Bybit's raw row carries `batchReleaseLimit`, its documented cap on credited deposits for the chain
(`"-1"` means unlimited). The cap applies to every send to Bybit: a wallet top-up (Scenario 1), an API
withdrawal from exchange A (Scenario 2) and a manual withdrawal in A's UI (2.9). Only `"-1"`
qualifies without more evidence. A finite limit requires the remaining allowance for the period,
after releases of older pending deposits against the same cap. No Bybit read in ccxt 4.5.85 shows
that allowance, so a finite, missing or malformed limit holds the plan or sheet. Repeat the check
in the recheck before OPEN or before the withdrawal, with a fresh raw read. A limit that was
`"-1"` at planning and is anything else at the recheck (for example `"1"`) means zero dispatch
and a new plan or sheet (verified offline).

## OKX

| Step | Call | Check |
|---|---|---|
| network data | `call_implicit_get {"exchange":"okx","account":"<alias>","method":"privateGetAssetCurrencies","params":{"ccy":"USDT"}}` | one raw row per chain: `chain` `USDT-TRC20`/`USDT-BSC`/`USDT-ERC20`/`USDT-TON`, `canDep`, `canWd`, `minDep`, `minWd`, `fee`, `wdTickSz`, `ctAddr`, `needTag`. Do not use `fetchDepositWithdrawFee` for OKX: its `info` keeps only one row (the last chain), verified offline |
| key check | `call_implicit_get {"exchange":"okx","account":"<alias>","method":"privateGetAccountConfig"}` | `data[0].perm` includes `read_only`; report the whole `perm` (for example `read_only,withdraw`), `label`, `ip` |
| gated read | `call_read_method {"exchange":"okx","account":"<alias>","method":"fetchDepositAddress","args":["USDT"],"params":{"network":"<code>"},"includeInfo":true}` | sends only `GET /api/v5/asset/deposit-address?ccy=USDT`; ccxt keeps only `selected: true` rows and one per network |
| raw read | `call_implicit_get {"exchange":"okx","account":"<alias>","method":"privateGetAssetDepositAddress","params":{"ccy":"USDT"}}` | `code: "0"`; the response lists every chain of the currency: keep rows with `ccy: "USDT"`, the chosen `chain` and `selected: true`, then require exactly one; its `addr`, memo and `chain` equal the gated `info` |

- Memo: OKX returns `tag`, `memo` or `pmtId`, or `addrEx` (TON: `addrEx.comment`). Use the
  field the raw row carries, exactly as a string. If `needTag` is true and no memo field is
  present, hold.
- `ctAddr` in the address row is a contract suffix. It must match the end of the reference
  contract, and the currency row's full `ctAddr` must equal it.
- `to` is the landing wallet: `6` funding, `18` trading. Record it as `Lands in`.
- Rows with `selected: false` are other addresses of the account and are not eligible.
  Two `selected: true` rows for one chain: ccxt silently kept the last one, so hold. No
  selected row for the chain, or a memo that differs between the gated and the raw read:
  hold (verified offline on a multi-chain response).
- Offline results: no key gives `AUTH_FAILED requires "apiKey" credential`, and no passphrase
  gives `requires "password" credential`, with nothing sent. A profile without `funds` gets
  `TIER_DISABLED` for both reads. Empty `data` makes the gated read fail with `InvalidAddress`
  and leaves the raw `data: []`. Key rejection `50120` comes back as `EXCHANGE_ERROR` (not
  `AUTH_FAILED`).

## Bitget

| Step | Call | Check |
|---|---|---|
| network data | `call_read_method {"exchange":"bitget","account":"<alias>","method":"fetchDepositWithdrawFee","args":["USDT"],"includeInfo":true}` (also works without a key) | `info.chains[]`: `chain`, `rechargeable`, `minDepositAmount`, `contractAddress`, `needTag` |
| key check | `call_implicit_get {"exchange":"bitget","account":"<alias>","method":"privateSpotGetV2SpotAccountInfo"}` | report `authorities` and `ips` as shown; an authority naming withdrawal is fine on a deposit-only profile |
| raw read (alone) | `call_implicit_get {"exchange":"bitget","account":"<alias>","method":"privateSpotGetV2SpotWalletDepositAddress","params":{"coin":"USDT","chain":"<live id>"}}` | `<live id>` is the `chain` of the network-data row whose contract matched the reference (`TRC20`, `BEP20`, `ERC20`, `TON`); `code: "00000"`; `data.chain` equals it, `data.coin` is `USDT`; `address` nonempty; `tag` a string |

- The raw method matches ccxt-mcp's gate pattern, so it is itself funds-gated
  (`TIER_DISABLED` without `funds`). It is the only recipient read on Bitget classic. Do not use
  `fetchDepositAddress`: for the code `BEP20` ccxt 4.5.85 sends `chain=BSC` (its source comments
  `'BEP20': 'BEP20'` out as "different for BEP20"), and Bitget's live public coin list names the
  chain `BEP20`. With the raw read and the live id, Bitget BEP20 is a native destination
  (verified offline; the fixture rejects `chain=BSC`, and the read never sent it).
- **Outbound BEP20 still holds.** A withdrawal from Bitget is built by ccxt, which sends `BSC`,
  and overriding it with `params.chain` would be invisible in the form
  ([rule 4](../SKILL.md#hard-rules)). No source shows that Bitget accepts `BSC`. Bitget sources
  use TRC20, ERC20 or TON ([outbound table](exchanges.md#outbound-withdraw)).
- Memo: `tag`. `needTag` in the network data is the published flag (live TON: `false`).
- The endpoint returns one object, so it cannot show duplicates. A row for another chain or an
  empty address: hold.
- Bitget UTA uses `privateUtaGetV3AccountDepositAddress`, which was not verified: hold, or the
  user chooses the UI.
- Landing wallet: not in the response; typically Spot.

## WhiteBIT

Native tools: [by venue](#native-tools-by-venue), always `conditional` on the
[operator evidence](#operator-evidence).

| Step | Call | Check |
|---|---|---|
| network data | `call_implicit_get {"exchange":"whitebit","method":"v4PublicGetFee"}` and `call_implicit_get {"exchange":"whitebit","method":"v4PublicGetAssets"}` | fee: `"USDT (<NET>)"` with `ticker`, `is_depositable`, `is_withdrawal`, `is_api_withdrawal`, `withdraw.min_amount`, `withdraw.max_amount`, `withdraw.fixed`, `withdraw.flex`, `deposit.min_amount`; assets: `USDT.can_deposit`, `can_withdraw`, `networks.deposits`, `networks.withdraws`, `currency_precision`, `is_memo`; **no contract** in either |
| recipient read | `call_read_method {"exchange":"whitebit","account":"<alias>","method":"fetchDepositAddress","args":["USDT"],"params":{"network":"<NET>"},"includeInfo":true}` | only with provisioning consent ([above](#provisioning-reads)) and after the evidence checks; sends a signed `POST /api/v4/main-account/address` with `ticker` and `network` (verified offline with the pinned ccxt); `info.account.address`, `info.account.memo`, `info.required.minAmount`, `maxAmount`, `fixedFee`, `flexFee` |
| source balance | `call_read_method {"exchange":"whitebit","account":"<alias>","method":"fetchBalance","params":{"account":"main"}}` | signed `POST /api/v4/main-account/balance`; `main_balance`. Not `type: main`: ccxt 4.5.85 strips `type` and then reads `/trade-account/balance` (verified offline) |
| withdrawal | `withdraw` with `network: "<NET>"`, `tag` = memo, `params {"uniqueId":"fundkit<plan id>"}` | ccxt sends the gross `POST /api/v4/main-account/withdraw` (WhiteBIT: "If you want fee to be added to the specified amount, you need to use" `/withdraw-pay`, which ccxt does not call), so the fee comes out of the amount. The response is `[]`; WhiteBIT says to check the request by `uniqueId` in the history, which `fetchWithdrawals ["USDT"] {"uniqueId": …}` reads |

- WhiteBIT signs every private read as a POST, and `call_implicit_get` refuses POST endpoints. So
  the gated normalized reads are the source. The address response does not name a chain: the
  request's `network` is the only chain evidence, and the address format cannot replace it (an EVM
  address looks the same on BSC and Ethereum).
- **Contract: operator evidence.** No WhiteBIT API (assets, fee, address) publishes a token contract
  or an explorer mapping. WhiteBIT's help centre (article 16546110583965) says the network's chain
  icon on the Wallet page links to the explorer, where the token contract is shown. The operator
  reads it there per network and direction and pins it in the [evidence file](#operator-evidence)
  (and, for the agent procedures, the [setup record](security.md#setup-record)). It must equal the
  reference contract; the counterparty venue's own API read must show the same contract on every
  route (each adapter checks its own). Every plan, address answer and sheet that uses it says
  "operator evidence, not an API field".
- **Entity.** WhiteBIT's compliance page says EEA accounts cannot deposit or withdraw USDT, and
  EEA and Turkey deposits can be frozen for the travel rule. The entity line must name
  `WhiteBIT.com` with a jurisdiction outside the EEA and Turkey; otherwise hold, in both
  directions (verified offline with Poland, Norway, Turkey and Germany).
- **Key, allowlist, limit.** No key-metadata read exists in ccxt 4.5.85, so the key's withdrawal
  right, its address allowlist and its withdrawal limit come from the evidence file, in the record
  bound to the connected key; any of them missing or stale holds. ccxt 4.5.85 has no WhiteBIT
  account read either, so the record's account is what the operator states (`identity:
  operator-stated`); the key fingerprint is what ties it to the connection.
- **Withdrawable amount.** `main_balance` includes deposits that are still held back (WhiteBIT
  changelog, 2026-09-30: `pending_deposit_amount` is "the part of `main_balance` that is still held
  back"), and POST `/api/v4/main-account/withdrawable-balance` is not in ccxt 4.5.85. Its
  `availableBalanceStable` is a stable-coin equivalent of the whole account, not USDT; see
  [withdrawable line](#withdrawable-line) for when a source qualifies and the manual route when it
  does not.
- **Memo.** WhiteBIT adds `memo` only when the currency needs one ("Memo if currency requires
  memo"). A TON deposit needs one, so a TON address without a memo holds, as does any chain while
  `is_memo` is true. A memo is kept exactly, leading zeros included.
- `required.minAmount` is `min`; WhiteBIT says a deposit below the minimum is recorded as
  uncredited and canceled after 7 days if it stays below. `required.fixedFee` is `d`; a nonzero
  `flexFee` holds (`DEPOSIT_FEE_UNKNOWN`), and so does a nonzero `maxAmount` (`INBOUND_CAP`). If
  `required` is missing, hold.

## MEXC

| Step | Call | Check |
|---|---|---|
| network data | `call_read_method {"exchange":"mexc","account":"<alias>","method":"fetchDepositWithdrawFee","args":["USDT"],"includeInfo":true}` | `info.networkList[]`: the row whose `netWork` is `TRX` / `BSC` / `ETH` / `TONCOIN`, with its `network` string, `depositEnable`, `contract`; no deposit minimum |
| key check | `call_implicit_get {"exchange":"mexc","account":"<alias>","method":"spotPrivateGetAccount"}` | proves only that the key signs. `canWithdraw`, `canTrade` and `permissions` describe the account, not the key, so the scope comes from the setup record's key rights: the recipient read needs `SPOT_ACCOUNT_READ` and `SPOT_WITHDRAW_READ` (MEXC's deposit-address and network reads need it); further rights such as `SPOT_WITHDRAW_WRITE` are fine, since the profile never calls a write |
| raw read (alone) | `call_implicit_get {"exchange":"mexc","account":"<alias>","method":"spotPrivateGetCapitalDepositAddress","params":{"coin":"USDT","network":"<network string of that row>"}}` | rows with `coin: "USDT"` and `network` equal to that string: exactly one; any other row: hold; memo in `memo` |

- MEXC's reference documents the address rows as `coin`, `network`, `address` and `memo`, with
  no `netWork`, and ccxt's parser comment shows `"memo": null`. ccxt's `fetchDepositAddress`
  maps the row by `netWork`, which such a row lacks, so it is not used. The raw method is
  itself funds-gated. The mapping from the chosen chain to the row's `network` string comes from
  the config row (sourced from the same network data), never from the network name.
- Memo: on TRC20, BEP20 and ERC20 a `memo: null` means none
  ([memo rule](#memo-absent-versus-empty)). A TON row without a string memo holds.
- **Minimum: unknown.** MEXC's [API reference](https://mexcdevelop.github.io/apidocs/spot_v3_en/)
  lists no deposit-minimum field for `capital/config/getall`. `depositTips` is free text with no
  defined format, so the skill does not read a minimum from it. `min` is
  [unknown](deposit-minimum.md), recorded as such with the 1 USDT recommendation, unless
  the user supplies MEXC's own minimum from its deposit page as a
  [per-plan human-read fact](../SKILL.md#per-plan-human-read-facts).
- **Rights.** MEXC documents a permission per endpoint: `GET /api/v3/capital/deposit/address`,
  `capital/config/getall` and the deposit and withdrawal histories need `SPOT_WITHDRAW_READ`,
  `GET /api/v3/account` needs `SPOT_ACCOUNT_READ`, while `POST /api/v3/capital/withdraw` and
  `POST /api/v3/capital/deposit/address` (generate an address) need `SPOT_WITHDRAW_WRITE`.
  A deposit-only key therefore has `SPOT_WITHDRAW_READ` but not `SPOT_WITHDRAW_WRITE`, and it
  cannot create an address.
- **Deposit record.** `fetchDeposits` returns MEXC's long `network` string raw (for example
  `BNB Smart Chain(BEP20)`), and ccxt 4.5.85 derives a unified network from it that is not a
  ccxt code (`BSC` for BEP20, the raw string for TON). Match the raw `network` with the config
  row's `network` string for the chosen chain; do not compare the unified field (verified
  offline: the matching string settles, another chain's string holds).
- Outbound: an outdated long id in `netWork` (for example `BNB Smart Chain(BEP20)`) holds the
  withdrawal. The withdrawal step comes from a valid live `withdrawIntegerMultiple`; `null`, as
  in MEXC's reference example, holds that network only ([outbound table](exchanges.md#outbound-withdraw)).

## KuCoin

| Step | Call | Check |
|---|---|---|
| network data | `call_implicit_get {"exchange":"kucoin","method":"publicGetCurrenciesCurrency","params":{"currency":"USDT"}}` | `data.chains[]`: `chainId`, `isDepositEnabled`, `depositMinSize`, `contractAddress`, `needTag` (the fields of KuCoin's published v3 schema) |
| key check | `call_implicit_get {"exchange":"kucoin","account":"<alias>","method":"privateGetUserApiKey"}` | `permission` includes `General`; report the whole `permission`, `isMaster`, `ipWhitelist`, `remark` (the server redacts `apiKey`) |
| raw read | `call_implicit_get {"exchange":"kucoin","account":"<alias>","method":"privateGetDepositAddresses","params":{"currency":"USDT","chain":"<chainId>","version":"v3"}}` | sends only `GET /api/v3/deposit-addresses`; chain-scoped: exactly one row, with `chainId` equal to the chosen id and `currency: "USDT"`, and no row for another chain; full `contractAddress` equals the reference; memo in `memo`; `expirationDate` `0` |

- ccxt's `fetchDepositAddress` uses KuCoin's v1 endpoint, which KuCoin lists as abandoned
  ([docs](https://www.kucoin.com/docs-new/abandoned-endpoints/account-funding/get-deposit-addresses-v1)).
  Do not use it. The raw name matches ccxt-mcp's gate, so the v3 read alone is funds-gated
  (`TIER_DISABLED` without `funds`, verified offline).
- **Expiration.** KuCoin's v3 schema says `expirationDate` applies only to the Lightning
  Network. On TRC20, BEP20, ERC20 or TON it must be `0` (or absent). Any other value is
  unexplained: hold (verified offline).
- `to` is the landing wallet (`MAIN` or `TRADE`). Record it as `Lands in`.
- **Deposit fee.** KuCoin's v3 currency schema has two optional chain fields:
  `depositFeeRate` ("Deposit fee rate (some currencies have this param; the default is
  empty)") and `depositTierFee` (no description). Use `d = depositFeeRate × amount` only when
  the rate is a decimal and the tier fee is empty. Both empty (the live public read of
  2026-11-25), a tier fee, or a value that is not a decimal: `d` is unknown and the route holds,
  unless the user supplies it from KuCoin's deposit page as a
  [per-plan human-read fact](../SKILL.md#per-plan-human-read-facts). An empty rate does not establish zero.
  Verified offline: rate `0` with no tier fee settles; a tier fee holds. KuCoin UTA accounts
  were not verified: hold.

## Gate

| Step | Call | Check |
|---|---|---|
| network data | `call_implicit_get {"exchange":"gate","method":"publicWalletGetCurrencyChains","params":{"currency":"USDT"}}` and `privateWalletGetWithdrawStatus` (above) | `chain`, `is_deposit_disabled`, `contract_address`, `is_tag`; `deposit` (fee) |
| key check | `call_implicit_get {"exchange":"gate","account":"<alias>","method":"privateAccountGetDetail"}` | report `ip_whitelist`, `key.mode`; the read has no permission fields, so the key scope rests on the setup record |
| raw read | `call_implicit_get {"exchange":"gate","account":"<alias>","method":"privateWalletGetDepositAddress","params":{"currency":"USDT"}}` | only with `provisioning: allowed` ([above](#provisioning-reads)); in `multichain_addresses`: exactly one row with the chosen `chain`, `obtain_failed: 0`; memo in `payment_id`; top-level `min_deposit_amount` |
| gated read | `call_read_method {"exchange":"gate","account":"<alias>","method":"fetchDepositAddress","args":["USDT"],"params":{"network":"<code>"},"includeInfo":true}` | equal to the raw row when it succeeds |

- ccxt validates every entry of `multichain_addresses`. One entry with `obtain_failed: 1`
  made the gated read fail for every chain (verified offline). The raw read is itself
  funds-gated, so it then stands alone as the source.
- **Minimum.** Gate's reference (and the official `gate-api` 7.2.184 SDK model) has an optional
  `min_deposit_amount` at the top level of the address response, next to `currency`, not per
  chain. It counts as the chain's minimum only when the unfiltered `multichain_addresses` list
  has exactly one row, that row is the chosen chain and it is eligible (`obtain_failed: 0`).
  A single row for another chain, several rows, or a failed row: Gate's minimum is not
  established for that chain (verified offline all three ways), so `min` is
  [unknown](deposit-minimum.md). A credit below a currency-level `min_deposit_amount` on such a
  response is contrary evidence and holds; an unreadable one holds.
- **Deposit fee.** `call_implicit_get {"exchange":"gate","account":"<alias>","method":"privateWalletGetWithdrawStatus","params":{"currency":"USDT"}}`
  returns `deposit`, which Gate's reference and the official SDK model describe as "Deposit fee".
  Gate has no per-chain deposit-fee field, so this currency-level value is `d` (verified offline,
  including a response without the field, which holds).
- Routes to Gate therefore use Gate's minimum when the address response is single-chain as
  above (verified offline), and an unknown minimum otherwise. The user may still supply
  Gate's own minimum from its deposit page as a
  [per-plan human-read fact](../SKILL.md#per-plan-human-read-facts); it then wins.

## Hyperliquid

Watch-only. A profile has only `walletAddress`, no `funds`, so every address method returns
`TIER_DISABLED` and the funds tools are not listed (verified offline). Hyperliquid is never a
USDT recipient or source.
