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
B's minimum the agent procedures (never the native tools) let the user choose to supply that one
value as a [per-plan human-read fact](../SKILL.md#per-plan-human-read-facts); a deposit fee is never
taken that way. A field counts only if the venue documents it, or if the
live field's own name states its meaning (basis "live field"). The agent never derives a field
from another field or from the address format. A source must be specific to the account's
entity: a value documented for one entity of a venue (for example Binance TH) does not establish
it for another (Binance.com).

| Destination | Recipient read | Key scope (no UID binding) | `d` | `min` | Status |
|---|---|---|---|---|---|
| Bybit | [SKILL.md flow](../SKILL.md#bybit-deposit-address) | `query-api`: `readOnly`, `permissions`, `isMaster` | 0, [Bybit fees page](https://www.bybit.com/en/help-center/article/Bybit-Fees-You-Need-to-Know) | `depositMin`; absent: unknown | native; `batchReleaseLimit` must be `"-1"` ([cap](#bybit-inbound-cap)) |
| OKX | currency-wide list, filtered to `ccy`, chain and `selected`, then exactly one | `account/config`: `perm`, `label`, `ip` | 0, [OKX help](https://www.okx.com/en-eu/help/do-i-need-to-pay-fees-for-deposit-and-withdrawal): no fee on deposits above the minimum | `minDep` from the raw currency rows; absent: unknown | native |
| Bitget (unified account, UTA) | raw funds-gated UTA address read alone, with the live chain id | v3 `account/info`: `permType`, `permissions`, `ips` | 0, [Bitget article](https://www.bitget.com/support/articles/12560603820706): "Bitget does not charge any fees for deposits." | `minDepositAmount`; absent: unknown | native on all four, BEP20 included ([Bitget](#bitget)); classic accounts and mode transitions: hold in the native tools (a classic account uses the [low-level guide](#bitget-classic-low-level-guide)) |
| Binance | default row of the address list | `apiRestrictions` flags | 0, [Binance fee page](https://www.binance.com/en/fee/cryptoFee): "Binance does not charge deposit fees." | none published (`depositDust` is not described in Binance's reference, only an example value, so it is never the minimum; unreadable holds, and a credit at or below a readable value is contrary evidence): unknown | native; `min` unknown |
| MEXC | raw funds-gated address list alone, rows matched by the config row's `network` string | `account`: the key signs, and the account flags `canDeposit` / `canWithdraw` (both bind: `canDeposit` must be `true` for a recipient); key rights from `apiKeyInfo` for this key (`permissions`, `status` `VALID`); IP allowlist from the setup record | 0, [MEXC Learn, 2026-10-20](https://www.mexc.com/learn/article/mexc-fees-explained-complete-trading-futures-withdrawal-fees-guide/1): "MEXC does not charge to receive crypto deposits" (a venue article, not a fee schedule) | no API field (`depositTips` is free text): unknown | native; `min` unknown |
| KuCoin (classic) | v3 address list | `user/api-key`: `permission`, `isMaster` | live `depositFeeRate` × amount when it is a decimal and `depositTierFee` is empty; absent (the live public read of 2026-11-29 carries neither field on any of the four USDT chains; on 2026-11-25 both were `null`), a tier fee (undocumented semantics) or a non-decimal: unknown. No KuCoin read fundkit makes shows this account's deposit fee ([KuCoin](#kucoin)) | `depositMinSize`; `null` (KuCoin's unset value) or absent: unknown | address native; with the rate unset, a source debit (`amountType: "debit"`) plans with `d` and the credit unknown, a withdrawal amount or a target credit holds; tier fee or non-decimal: hold; UTA: hold |
| WhiteBIT | address object for the requested network (may provision, [below](#provisioning-reads)) | none in ccxt 4.5.85 | the public fee row's `deposit.fixed` (`null`: none) equal to the address answer's `required.fixedFee`; both flex fees present and zero ([WhiteBIT](#whitebit)) | every published one, equal: `limits.deposit.<net>.min` (or `min_deposit` without network limits), the fee row's `deposit.min_amount`, `required.minAmount`; none: unknown. That reconciled minimum binds the credit; the public ones also bind the smallest incoming deposit before the fee, and the smallest public per-deposit maximum (`limits.deposit.<net>.max`, `deposit.max_amount`, `max_deposit`; `required.maxAmount` is not a cap) binds the largest incoming deposit, never the credit | conditional: the native tools read the address, memo, fees and minimum, and take the contract pin and the entity line from the operator's [evidence file](#operator-evidence) (EEA and Turkey hold); without them: hold |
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
| Per-plan fact | only if the user opts in, for one plan | B's deposit minimum read on B's deposit page ([rule](../SKILL.md#per-plan-human-read-facts)); never a deposit fee |

**Route outcomes on the current venue set are not measured.** The eight venues give 56 directed
USDT pairs. The documented flows for them are agent procedures that have not been run as a test
on this set or under the [current minimum rule](deposit-minimum.md), so no count of settling or
holding routes is claimed, and none of the rules below shows that a real route is ready. By the
rules (not a measured result):

- Every API route uses the common setup and, depending on the venues, venue-specific facts; none
  runs on live fields alone.
- WhiteBIT as source: the native tools read the withdrawable USDT live and bound it without any rate
  ([withdrawable USDT](#withdrawable-usdt)); an amount above that bound holds
  `WITHDRAWABLE_ACCOUNT_CAP_UNPROVEN`. The agent procedures (no native tools) still use the
  [manual withdrawal sheet](../SKILL.md#29-manual-withdrawal-in-exchange-as-ui) in WhiteBIT's UI.
- Into Binance, MEXC and Gate (multi-chain address response) the minimum is unknown: the plan
  carries the 1 USDT recommendation, not a check. Into KuCoin no read fundkit makes shows the
  account's deposit fee ([KuCoin](#kucoin)): the native tool plans only a source debit there, with
  the fee and credit unknown; a withdrawal amount or a target credit holds.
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
| OKX | key check `perm` has `read_only`; `asset/currencies?ccy=USDT` and the raw `asset/deposit-address?ccy=USDT` are each validated whole before a chain or selected row is looked up: every member must be an object whose `ccy` is exactly the string `USDT` (a `null`, number, boolean, string or list member, or a row whose `ccy` is another currency, absent, padded, differently cased or not a string, wherever it stands, holds: `BAD_RESPONSE` in the currency list, `WRONG_COIN` in the address list; no member is skipped; the message names the list, the member's place (`member i of n`) and the field and its kind (`is a string, not an object`, `has no ccy`, `has a ccy string that is not exactly USDT`, `has ccy a list, not a string`) and never quotes the member or its `ccy`; on a fresh profile pinned ccxt's own market load reads the currency list first, inside the key check, and fails on a non-object member, so the lookup is an error with no address and nothing is planned: the key check's ccxt-mcp `INTERNAL_ERROR` keeps its code with fundkit's own text (`OKX account config read (privateGetAccountConfig) failed inside ccxt-mcp or ccxt …`), never ccxt's exception text, which can quote the member; the failure stays with that profile, so the same host answers the same until it restarts, even after the list is valid again; a new host starts a new profile, which loads again, or from ccxt-mcp's own disk cache once a load has succeeded); `asset/currencies` row for the chain (`ccy` USDT, full `ctAddr`, `canDep`, `depQuotaFixed` exactly the documented `""` ("Return empty string if there is no deposit limit"; a limit holds `INBOUND_CAP`, a missing field or another type `INBOUND_CAP_UNREADABLE`, never "no limit")); gated `fetchDepositAddress` and raw `asset/deposit-address`: exactly one `selected` row for the chain, `ctAddr` suffix on that row and on the gated read's own row (`info`, a second answer of the same endpoint; missing or another chain's: `CONTRACT_MISMATCH`), one memo field (`tag`/`memo`/`pmtId`/`addrEx.comment`), equal in both reads and nonempty when returned, the unified `address` the raw `addr` and the unified `tag` the raw memo (unset only when the row has none; `READS_DISAGREE`, naming the field) (`MEMO_REQUIRED_MISSING`), `needTag` a Boolean (else `MEMO_FLAG_UNKNOWN`); `min` `minDep`, `d` 0 | `perm` has `withdraw`; `canWd`, exact `fee`, `burningFeeRate` the documented `""` of OKX's example or zero (missing or `null`: `SOURCE_FIELDS`), `minWd`, `maxWd` a decimal (OKX documents no empty value: missing, `""` or `null` hold `SOURCE_FIELDS`), step from `wdTickSz`; the 24 h quota: `wdQuota` and `usedWdQuota` are USD, both must be decimal strings (`WITHDRAW_QUOTA_UNREADABLE`), and the debit must fit the remaining quota through OKX's own USD valuation, never as one USD per USDT: one USDT is worth at most `asset-valuation?ccy=USD` `details.funding` (a successful answer must hold exactly one aggregate: `[]`, or a second row in either order, identical, conflicting or malformed, holds `WITHDRAW_QUOTA_UNREADABLE`; no aggregate is chosen, and the trading bound never stands in for an unreadable valuation) / funding `availBal` (`asset/balances?ccy=USDT`, read before and after, equal; each snapshot is validated whole before any figure is used: code `0` and a `data` list, `[]` is 0, otherwise exactly one object whose `ccy` is exactly `USDT` with decimal-string `bal` and `availBal` (other fields are ignored); any other list, such as a second row in either order (another currency, `null`, or a row with no `ccy`) or one row of another, absent, padded, differently cased or non-string `ccy`, or not an object, holds `WITHDRAW_QUOTA_UNREADABLE`, no row is filtered away; in each snapshot `availBal` at most `bal`, else the snapshot contradicts itself and proves neither the availability nor the unit value, whatever other valuation exists: `WITHDRAW_QUOTA_UNREADABLE`), or `account/balance?ccy=USDT` `eqUsd` / `eq` when the trading account holds USDT (an `eqUsd` of 0 for a positive `eq` contradicts itself and bounds nothing), the smaller of the two, every printed figure moved one unit of its last digit the unsafe way, in its own printed precision (counted on the trimmed text: whitespace adds no decimal place, trailing zeros keep theirs) and the denominator included (funding `100.00` USD over `availBal` `100` USDT bounds one USDT by 100.01 / 99; with `wdQuota` `50.00` and `usedWdQuota` `0.00` the bound is floor12(49.98 × 99 / 100.01) = 49.475252474752 USDT, at prepare and at both rechecks) (above it: `WITHDRAW_QUOTA_UNPROVEN`; the plan shows `withdrawQuota`); before the card and again after the approval, right before the withdrawal, the plan profile reads the currency row, funding USDT and valuation again: changed `wdQuota`/`usedWdQuota` (`WITHDRAW_QUOTA_CHANGED`) or `fee` (`FEE_CHANGED`), `canWd` off, a failed read, a debit above the funding `availBal` or above the re-derived bound send nothing (`SOURCE_RECHECK_FAILED`, no second card); the funding wallet's available USDT (the plan's `available`, compared with the debit at prepare and at both rechecks) is the `availBal` of a third fresh `asset/balances?ccy=USDT` snapshot read after the valuation, held to the same rules (code `0`; `[]` is 0; otherwise exactly one exact-`USDT` object, decimal strings, `availBal` at most `bal`; anything else `WITHDRAW_QUOTA_UNREADABLE`), never ccxt's unified `fetchBalance`, whose unscoped read of the same endpoint is not checked; `params {"fee": "<f>"}` |
| Bitget (unified account, UTA) | account mode: a successful GET `/api/v3/account/settings` (`code` `00000`) with `accountMode` `unified` or `hybrid`; `upgrading` or `switching` (a transition) holds `ACCOUNT_MODE_UNSUPPORTED`; any failed read, whatever its code or wording (an `AUTH_FAILED`, a "Classic Account mode" or "Unified Account mode" sentence, a permission error, a timeout), another code, or any other `accountMode` holds `ACCOUNT_MODE_UNREADABLE`: Bitget documents no positive answer for a classic account, so a classic account never plans, and a failure is never taken as a mode (pinned ccxt itself reads any failed settings call as classic); coin row chain (contract, `rechargeable`, `needTag` `"true"`/`"false"`, else `MEMO_FLAG_UNKNOWN`); raw UTA `account/deposit-address` with the live id (`BEP20`): `code` `00000`, `coin` USDT, `chain` the same name in either case (Bitget's example answers `erc20`; `bsc` is not `BEP20`), `tag` present (`null` means none, and holds where `needTag` is true); `min` `minDepositAmount`, `d` 0 | key `permissions` (v3 `account/info`) must contain `withdraw` on a `read-and-write` key (a list without it: `SOURCE_KEY_CANNOT_WITHDRAW`; no list, or `withdraw` on a `read-only` key: `SOURCE_KEY_RIGHT_UNKNOWN`; a list without `uta_mgt`: `KEY_CANNOT_READ`); same mode read; BEP20 holds (`OUTBOUND_CHAIN_UNVERIFIED`: ccxt sends `chain=BSC`); `withdrawable`, `extraWithdrawFee` present and 0, `withdrawFee`, `minWithdrawAmount`, step from `withdrawMinScale` and `withdrawStep` (present; `"0"`: the scale step); a row without `extraWithdrawFee` or `withdrawStep` holds `SOURCE_FIELDS`, never zero; funding USDT from `account/funding-assets?coin=USDT` `available` (no row: 0; two rows or no decimal: unreadable); `params {"uta": true, "accountType": "funding"}` (ccxt builds `POST /api/v3/account/withdrawal`, debited from the funding account only) |
| Gate | provisioning read (`--allow-provisioning gate` on the session, else `PROVISIONING_NOT_AUTHORIZED` before the address read); `currency_chains` row (contract, `is_disabled`/`is_deposit_disabled` 0, `is_tag` `0`/`1`, else `MEMO_FLAG_UNKNOWN`); `deposit_address` `currency` USDT, exactly one row for the chain, eligible, `payment_id` present; ccxt's read must agree (an obtained, nonempty recipient equal to the raw row, its own row `obtain_failed` 0 with `payment_id` read by the raw row's validator and equal to the raw memo, the unified tag unset only for a raw `""`), or fail only because another entry failed; `d` `withdraw_status.deposit` (missing: `DEPOSIT_FEE_UNKNOWN`); `min` [as above](#gate) | the key read has no permission fields, so the withdrawal right is the `key` line of the operator's [evidence file](#operator-evidence), in the record bound to this key whose `binding.account.id` is the `user_id` this key check shows (`readiness: conditional`; missing, stale, unsafe, not imported, bound to another key or another user ID: `SOURCE_KEY_RIGHT_UNKNOWN`, with `evidence` naming why; `withdraw: false`: `SOURCE_KEY_CANNOT_WITHDRAW`); `is_withdraw_disabled` 0 (TON: 1 in the live shape), `withdraw_fix_on_chains`, `withdraw_percent_on_chains` 0%, the larger minimum, `withdraw_eachtime_limit` and `withdraw_day_limit_remain`, step 0.0001 and the chain `decimal`; spot balance; the recipient must be exactly one row, across every page, of `GET /wallet/saved_address?currency=USDT&chain=<id>&limit=100&page=<n>` (`privateWalletGetSavedAddress`; Gate answers at most 100 per page and no total, so pages are read from 1 until one is shorter than 100, at most 50) with `currency` USDT, that `chain`, the address character for character and `tag` equal to the memo, `verified` `"1"` (`RECIPIENT_NOT_WHITELISTED`, `RECIPIENT_NOT_VERIFIED`; the entry on two pages, or twice: `AMBIGUOUS_ROWS`; a failed or off-schema page, or no last page: `WHITELIST_UNREADABLE`), read again, every page, on the plan profile before the card and after the approval (`SOURCE_RECHECK_FAILED`) |
| KuCoin (classic) | account mode `selfAccountMode` must be `CLASSIC` (`utaPrivateGetAccountMode`); key `permission` has `General`; v3 currency chain (contract, `isDepositEnabled`, `needTag`: a required boolean of KuCoin's schema, so missing, `null` or a string holds `MEMO_FLAG_UNKNOWN`, never "no memo"; the prepare and each recheck read this row twice, for the recipient and for the deposit facts, and the second read must show the same `needTag`, else `READS_DISAGREE`); v3 address: exactly one row, `chainId`, `currency` USDT, full contract, `expirationDate` 0, `memo` present (`""`: none; held where `needTag` is true, as on the live TON row); `min` `depositMinSize` (`null`: unknown); `d` = `depositFeeRate` × amount only with a decimal rate and an empty `depositTierFee`; with the rate unset (absent, as on the live public read of 2026-11-29, `null` or `""`) and no tier fee the fee is unknown and only a source debit (`amountType: "debit"`) plans, with the credit unknown, while a withdrawal amount or a target credit holds `DEPOSIT_FEE_UNKNOWN`; a tier fee or a rate that is not a decimal string holds `DEPOSIT_FEE_UNKNOWN`; `depositMinSize` and `maxDeposit` (optional, "only applicable to Lightning Network"; absent, `null` or `""`: none; a value it does carry binds) apply to the deposit reaching the address before KuCoin's fee, whether that fee is known or unknown (`BELOW_DEPOSIT_MIN`, `ABOVE_DEPOSIT_MAX`), and a known fee must still leave a positive credit | mode `CLASSIC`; `permission` has `Withdrawal`; `isWithdrawEnabled`, `withdrawFeeRate` 0, `withdrawalMinFee`, `withdrawalMinSize`, `maxWithdraw` (optional in KuCoin's schema: absent or `null` is no chain maximum, a value binds), step from `withdrawPrecision`; main balance; the signed `GET /api/v1/withdrawals/quotas?currency=USDT&chain=<chainId>` (`privateGetWithdrawalsQuotas`): `currency` USDT, `chain` and the selected public row's `chainName` both nonblank strings (absent, `null`, blank or another type: `SOURCE_FIELDS`) and exactly equal (`WRONG_CHAIN`; the row is still chosen by `chainId` and contract, and the quota request stays scoped to the `chainId`), `isWithdrawEnabled: true` (else `WITHDRAW_DISABLED`), `availableAmount` bounds the debit (`INSUFFICIENT_BALANCE`), `remainAmount` the amount (`ABOVE_WITHDRAW_MAX`), `withdrawMinFee` equal to the coin row's fee (`FEE_NOT_EXACT`), the larger `withdrawMinSize` and step from `precision`; a failed or off-schema read holds `SOURCE_FIELDS` |
| MEXC | the account flag `canDeposit` from the key check (`GET /api/v3/account`) must be `true` (`false`: `DEPOSIT_DISABLED`; missing or not a boolean: `ACCOUNT_DEPOSIT_UNKNOWN`); config row by `netWork` (`TRX`, `BSC`, `ETH`, `TONCOIN`; a long id is no row), its `network` string, `contract`, `depositEnable`; raw `capital/deposit/address` asked for that string: every row `coin` USDT and that `network`, exactly one; `memo: null` means none on TRC20, BEP20 and ERC20, TON needs a nonempty memo; `min` unknown, `d` 0 | key right from GET `/api/v3/apiKeyInfo` (`spotPrivateGetApiKeyInfo`): the session adds this profile's own `accessKey`; an entry is about this key only when every identity field it carries (`apikey` or `accessKey`) is that key (it arrives redacted, `[redacted:apiKey]`), and exactly one such entry decides, in either shape and also inside a list; its `status` must be MEXC's documented `VALID` (exactly) and its `remainingValidity` a documented value, `-999` (permanent) or a whole number of days above 0 (a number, or a decimal string of one), and its `permissions` must contain `SPOT_WITHDRAW_WRITE`; a list without it, `status` `DELETE` or `FROZEN`, a `remainingValidity` of 0 (expired), or the account flag `canWithdraw: false` holds `SOURCE_KEY_CANNOT_WITHDRAW` (a `canWithdraw` other than `true` never grants: `SOURCE_KEY_RIGHT_UNKNOWN`); any other status (`1`, `NORMAL`, `valid`, …), a missing, fractional or other negative `remainingValidity`, and a failed, foreign, mixed-identity, ambiguous or permission-less answer hold `SOURCE_KEY_RIGHT_UNKNOWN`; a foreign key is never repeated in an answer; `withdrawEnable`, `withdrawFee`, `withdrawMin`, `withdrawMax`; `withdrawIntegerMultiple`, which MEXC's response table documents as "Withdraw amount increment" without documenting its encoding: the amount must be a whole multiple of it, which fits it read either as the increment itself or as a count of decimal places (`AMOUNT_STEP`; `null`, `0` or not an exact decimal: `SOURCE_FIELDS`); spot balance; the key check (account flags and `apiKeyInfo`) is read again on every address, prepare and recheck, never reused from an earlier call |
| WhiteBIT (conditional) | [evidence file](#operator-evidence) first, before credentials and before the address read: entity `WhiteBIT.com` outside the EEA and Turkey, a fresh `deposit` contract pin for the network equal to the reference contract; public `assets` (`can_deposit`, `networks.deposits`, `is_memo`) and `fee` row `USDT (<NET>)` (`ticker`, `is_depositable`), both through the typed reads `usdtAsset` and `usdtFees`, which narrow the full lists to USDT inside the profile process before ccxt-mcp serializes them (its 80000-character result budget would otherwise replace a long list with a truncation marker); provisioning read `fetchDepositAddress {network}` (`--allow-provisioning whitebit`): `account.address`, `account.memo` (TON, or `is_memo: true`: required; a returned `""` is a missing memo, `MEMO_REQUIRED_MISSING`, whatever the unified tag), unified address and tag equal to the raw ones (`READS_DISAGREE`, naming the field), the unified `network` unset (ccxt 4.5.85 sets none) or the requested one (another: `WRONG_CHAIN`); `d` the fixed fee both answers publish: the fee row's `deposit.fixed` (`null`: none) must equal `required.fixedFee` (`READS_DISAGREE`), and both flex fees (`deposit.flex`, `null` or `{percent, min_fee, max_fee}`; `required.flexFee` `{percent, minFee, maxFee}`, the maximum optional) must be zero (a percentage, a missing fee field or a malformed flex object: `DEPOSIT_FEE_UNKNOWN`); `min` from every place WhiteBIT publishes one, all equal (`READS_DISAGREE`): `limits.deposit.<net>.min` (or `min_deposit` without network limits), the fee row's `deposit.min_amount`, `required.minAmount`; the per-deposit maximum is the smallest public one, `limits.deposit.<net>.max`, the fee row's `deposit.max_amount` (optional) and `max_deposit` (`"0"`: none), against the largest possible credit (`ABOVE_DEPOSIT_MAX`); `required.maxAmount` is not a cap ("Crediting a crypto deposit does not check this maximum") | one-time enrollment facts from the [evidence file](#operator-evidence) (the record bound to this key and role, from a file the operator imported): entity, a fresh `withdraw` contract pin, `key.withdraw: true`; `can_withdraw`, `networks.withdraws`, `is_withdrawal` and `is_api_withdrawal`, `withdraw.fixed` (present; `null`: none), `withdraw.flex` (present; `null` or zero; a percentage: `FEE_NOT_EXACT`; malformed: `SOURCE_FIELDS`), the largest published minimum (`withdraw.min_amount`, `limits.withdraw.<net>.min`, `min_withdraw`; none: `SOURCE_FIELDS`), the smallest published maximum (`withdraw.max_amount`, optional, `limits.withdraw.<net>.max`, `max_withdraw`; absent or `"0"`: none), step from `currency_precision`; the withdrawable USDT read live by `fundkit_typed_read` (main balance, withdrawable balance, main balance again) and bounded without a rate ([withdrawable USDT](#withdrawable-usdt): `INSUFFICIENT_BALANCE`, `WITHDRAWABLE_ACCOUNT_CAP_UNPROVEN`, `WITHDRAWABLE_UNREADABLE`, `READS_DISAGREE`), read again before the card and after the approval (`SOURCE_RECHECK_FAILED`); fee model `included` (ccxt sends the gross `/main-account/withdraw`); `params {"uniqueId": "fundkit<plan id>"}`, reconciled read-only by that id |

**Rechecks before sending (all eight venues, one shared check).** `fundkit_transfer_confirm` evaluates
the plan again the way `fundkit_transfer_prepare` did, twice: before the card, and after the human's
approval right before the withdrawal is submitted. In this order:

1. the operator evidence of both accounts (where the plan relies on it);
2. the source key's state and withdrawal right (its key check, on the plan profile: for example a MEXC
   key that became `FROZEN`, or a failed `apiKeyInfo` read; before the card the key check runs first,
   since Gate's evidence record is matched to the user ID it shows). A key check that carries account
   state or operator evidence (MEXC, Gate, WhiteBIT) is also read again on every address and prepare in
   the same host, never reused;
3. the whole source through the plan profile: the network row (withdrawals enabled, fee and fee model
   unchanged, `minWd`/`maxWd`, step, OKX `burningFeeRate`), the wallet funds, quotas (OKX's USD quota
   bound and its unchanged `wdQuota`/`usedWdQuota`, KuCoin's withdrawal quota), the venue's own amount
   reads (WhiteBIT's withdrawable USDT) and the route check on the plan's recipient (Gate's verified
   saved address, every page of the book again, WhiteBIT's allowlist);
4. the whole destination through a deposit-only profile: key check (MEXC `canDeposit`), recipient and
   memo unchanged, deposits enabled, the same minimum, uninterpreted fields and deposit fee, the
   venue's own inbound-cap holds (OKX `depQuotaFixed`, Bybit `batchReleaseLimit`) and any per-deposit
   cap (KuCoin `maxDeposit`, WhiteBIT's public network, fee-row and asset maxima) against the largest
   possible credit.

Any change, failed read (a rate limit included) or a recheck that takes longer than 15 s sends
nothing: `not-sent` with `SOURCE_RECHECK_FAILED` or `DESTINATION_RECHECK_FAILED` (or the evidence
code), `when` (`before the card` or `after the approval`) and the inner code first in `detail`. A
failure before the card shows no card; one after the approval shows no second card, and the
withdrawal is never submitted. A retry of the same plan returns the same result (`duplicate`). Only
an error from the submitted withdrawal itself can be `unknown`. A key check that fails to read
(a rate limit, a network error) is such a failed read on both rechecks; a key the read shows unable to
withdraw keeps its own code (`SOURCE_KEY_CANNOT_WITHDRAW`, `SOURCE_KEY_RIGHT_UNKNOWN`) before the card.

**Missing is not none.** A withdrawal maximum, fee or fee rate, or deposit cap counts as "none" only
where the venue documents what none is, never because a field it always answers is absent:

- documented none values: OKX `burningFeeRate` `""` (its example) or zero and `depQuotaFixed` `""`;
  Bybit `withdrawMax` `"-1"` ("-1 indicates no limit"); KuCoin `maxWithdraw` and `maxDeposit` `null`;
  WhiteBIT `fixed` / `flex` `null` on the public fee rows ("`null` if no fixed / flexible fee applies")
  and a maximum of `"0"` ("0 if unlimited"); Bitget `withdrawStep` `"0"`;
- documented optional fields, whose absence is none: KuCoin `maxWithdraw` and `maxDeposit` (not in
  the schema's required list; `maxDeposit` "only applicable to Lightning Network"), WhiteBIT's fee-row
  `max_amount` ("absence typically indicates no upper limit applies"), the flex maximum fee and the
  per-network `limits` (other published maxima still bind);
- everything else that is missing, at prepare or at either recheck, holds (`SOURCE_FIELDS`, or
  `DEPOSIT_FEE_UNKNOWN` / `DESTINATION_FIELD_UNREADABLE` on the destination) and is never "no limit"
  or "no fee": OKX `maxWd` and `burningFeeRate`, Binance `withdrawMax`, Bybit `withdrawMax` and
  `withdrawPercentageFee`, Bitget `extraWithdrawFee` and `withdrawStep`, Gate
  `withdraw_eachtime_limit` and `withdraw_day_limit_remain`, KuCoin `withdrawFeeRate` and `needTag`
  (`MEMO_FLAG_UNKNOWN`), MEXC `withdrawMax`, WhiteBIT `withdraw.fixed`, `withdraw.flex`,
  `deposit.fixed`, `deposit.flex`, `required.fixedFee` and `required.flexFee`.

Bybit's `remainAmount` is no longer read: its reference marks it "Deprecated field, please ignore".
WhiteBIT's `required.maxAmount` is not a cap: "Crediting a crypto deposit does not check this
maximum".

A source's withdrawal right is read on every prepare and again on the plan profile before the card
and after the approval. Only a right shown as granted authorizes either: a right shown as missing holds
`SOURCE_KEY_CANNOT_WITHDRAW`, and a right that is not shown (no field, a failed or foreign read, a
missing or stale evidence line) holds `SOURCE_KEY_RIGHT_UNKNOWN`. Every withdrawal fee model on the
new venues except WhiteBIT is `unconfirmed`, so the conservative credit subtracts the fee; WhiteBIT's
is `included` (the fee comes out of the amount).

**Documented versus tested key rights.** Bitget's and MEXC's rules above follow their documented
fields; no live key of either was tested. Bitget: GET `/api/v3/account/info` ("No permission
required") lists `permType` (`read-only`, `read-and-write`) and `permissions` (`uta_mgt`,
`uta_trade`, `withdraw`, …), and the UTA withdrawal needs "UTA withdrawal"
([Bitget UTA account settings](https://www.bitget.com/docs/catalog/account/account-settings),
[deposit and withdrawal](https://www.bitget.com/docs/catalog/account/deposit-withdrawal), read
2026-11-29, no page date). The native tools do not read the classic v2 `authorities` (`wwow`): a
classic account holds there on its mode, and a failed v3 read is never taken as classic. The
[low-level guide](#bitget-classic-low-level-guide) still serves a classic account with the base's v2
key check (report `authorities`), v2 deposit address and a `{"uta": false}` withdrawal. MEXC: GET `/api/v3/apiKeyInfo` for the profile's own `accessKey` must answer for
that key (`apikey` or `accessKey`) with `status` `VALID` and a documented `remainingValidity`, with
`SPOT_WITHDRAW_WRITE` in `permissions`. MEXC's
[Query APIKey Info](https://www.mexc.com/api-docs/spot-v3/spot-account-trade/query-api-key-info)
(read 2026-11-29 through a fetch summary, no page date; a direct download answered HTTP 403) says
"API Key status: VALID, DELETE, or FROZEN" and "Remaining validity in days: -999 for permanent, 0 if
expired, greater than 0 if active"; its table names `apikey`, its example `accessKey`. The fixtures
follow those documented shapes; a live answer that differs (another code, a redaction fundkit does not
expect) holds `SOURCE_KEY_RIGHT_UNKNOWN`, never grants.

**Readiness.** A verified address answer says `verification`, a ready plan `readiness`: `native`
when every fact is a live venue field, `conditional` when any fact is [operator
evidence](#operator-evidence) (WhiteBIT on either end; Gate as source). `conditions[]` lists each
such fact with its source, time, maximum age, digest and the key fingerprint it is bound to
(`boundTo`, with `identity` `verified` on Gate and `operator-stated` on WhiteBIT); the agent shows them
before the card, the card lists them, and before the withdrawal each must still be in the record bound
to the same key, unchanged, in a file still imported and inside its maximum age
(`OPERATOR_EVIDENCE_CHANGED`, `_STALE`, `_BINDING_MISMATCH`, `_NOT_IMPORTED`; nothing is sent). A
source key rotated after the prepare sends nothing (`CREDENTIALS_CHANGED`).

**Enrollment versus per-transfer input.** Every operator fact still read is a one-time enrollment
fact about the account or its key, never a value of one transfer: WhiteBIT's entity, its USDT
contract pins per network and direction, and as source its key's withdrawal right and the account's
withdrawal allowlist setting; Gate's key withdrawal right as source. Each answer says so in `operatorInputs`: `enrollment` names these facts,
`perTransfer` lists any operator-typed per-transfer value, and is empty on every route. Each
transfer's own inputs are the request (`from`, `to`, `amount`, optionally `network`); every amount,
fee, minimum, limit, balance and venue state is read live. The one-time enrollment per account, and
why it is not automatic:

| Venue, side | Enrollment fact | Why no API read replaces it |
|---|---|---|
| WhiteBIT, both | `entity`: `WhiteBIT.com`, jurisdiction outside the EEA and Turkey | no WhiteBIT read names the account's entity or country; EEA accounts cannot deposit or withdraw USDT |
| WhiteBIT, both | `contracts[]`: the USDT contract per network and direction | no WhiteBIT API (assets, fee, address) publishes a token contract |
| WhiteBIT, source | `key.withdraw` | WhiteBIT documents no read of a main-account key's permissions (only sub-account keys are listed, by the main account) |
| WhiteBIT, source | `key.addressAllowlist`: `{"enabled": false}`, or `{"enabled": true, "entries": [{network, address, memo?}]}` with each destination address used | WhiteBIT's account allowlist (Settings > Allowlist, switched and edited with 2FA; [help article 33181700172061](https://help.whitebit.com/hc/en-gb/articles/33181700172061): "allowing you to withdraw them only to addresses on this list") has no API read; unknown holds `ALLOWLIST_UNKNOWN`, on without the recipient (network, address and memo, character for character) holds `RECIPIENT_NOT_ALLOWLISTED` |
| Gate, source | `key.withdraw` | Gate's `GET /account/main_keys` (in ccxt 4.5.85 as `privateAccountGetMainKeys`) lists `perms` whose documented names (`wallet`, `spot`, `futures`, `delivery`, `earn`, `custody`, `options`, `account`, `loan`, `margin`, `unified`, `copy`, …; [gateapi-go v7.2.184 `AccountKeyInfoPerms`](https://github.com/gate/gateapi-go/blob/master/docs/AccountKeyInfoPerms.md), updated 2026-09-17) include no withdrawal permission |

Each is bound to the key fingerprint, has its maximum age (entity and pins 90 days, key 30 days) and
is imported once per session by the operator in a terminal ([import](#import-into-the-session)).
Gate and WhiteBIT as destination also need the session's provisioning consent
(`--allow-provisioning`), given once when the session starts.

**What the operator does, and when.** None of it is per transfer:

| When | Operator step | Per transfer? |
|---|---|---|
| once per account (and again after a key rotation) | write the record: entity, contract pins, key right, allowlist setting, bound to the key fingerprint | no |
| every 30 days (key line) and every 90 days (entity, pins) | read the fact again on the venue and update `checkedAt` / `pinnedAt`; an older fact holds `OPERATOR_EVIDENCE_STALE` | no |
| once per session (each `fundkit session`) | `fundkit evidence import <venue>` in a terminal, typing the code it shows; also after any edit of the file | no |
| once per destination address (Gate saved address, WhiteBIT allowlist when on) | save and verify the destination address on the source venue (2FA) and, for WhiteBIT, list it in the record | no |
| each transfer | nothing: `from`, `to`, `amount` (and optionally `network`) are the whole request; every amount, balance, quota, fee and minimum is read live, and the card is the only approval | — |

The evidence is read again before the card and once more after the approval, right before the
withdrawal: a file imported while the card was open with a changed section (an allowlist switched
on, another entity, a re-sourced pin, a withdrawn key right) sends nothing
(`OPERATOR_EVIDENCE_CHANGED`). Each fact is compared with exactly the record section it was read from.

Offline outcome, measured with synthetic fixtures through `fundkit_transfer_prepare` (all 56 directed
pairs, 25 USDT, no network given) in one operator session with the three passphrases and
`--allow-provisioning gate,whitebit` (`tests/test_evidence_binding.py`, `ScenarioMatrixTests`).
`ready` is native, `conditional` is ready on live reads plus the one-time enrollment facts,
`manual` is a hold that offers a manual route (none is left), `held` is any other hold. The 36 pairs
that touch neither WhiteBIT nor a Gate source are `ready` in every scenario, and no ready pair in any
scenario has an entry in `operatorInputs.perTransfer`.

| Scenario | ready | conditional | manual | held | holds |
|---|---|---|---|---|---|
| no evidence files | 36 | 0 | 0 | 20 | WhiteBIT pairs `OPERATOR_EVIDENCE_MISSING` before credentials (14); Gate sources `SOURCE_KEY_RIGHT_UNKNOWN` (6) |
| evidence files written, not imported | 36 | 0 | 0 | 20 | into WhiteBIT `OPERATOR_EVIDENCE_NOT_IMPORTED` (6); WhiteBIT and Gate sources `SOURCE_KEY_RIGHT_UNKNOWN` with `evidence: OPERATOR_EVIDENCE_NOT_IMPORTED` (14) |
| imported; WhiteBIT nothing held back | 36 | 20 | 0 | 0 | none |
| imported; WhiteBIT's documented example (partially locked), main 300 USDT | 36 | 20 | 0 | 0 | none: the 25 USDT are within the proven 206.550640348154 USDT |
| imported; WhiteBIT USDT fully held back (`assets.USDT` 0) | 36 | 13 | 0 | 7 | every WhiteBIT source `INSUFFICIENT_BALANCE` |
| imported; WhiteBIT withdrawable read failing | 36 | 13 | 0 | 7 | every WhiteBIT source `WITHDRAWABLE_UNREADABLE` |
| WhiteBIT allowlist on, every destination address listed | 36 | 20 | 0 | 0 | — |
| WhiteBIT allowlist on, nothing listed | 36 | 13 | 0 | 7 | WhiteBIT sources `RECIPIENT_NOT_ALLOWLISTED` (7) |
| account B's keys (WhiteBIT, Gate) with account A's evidence | 36 | 0 | 0 | 20 | into WhiteBIT `OPERATOR_EVIDENCE_BINDING_MISMATCH` (6); sources `SOURCE_KEY_RIGHT_UNKNOWN` with that `evidence` (14) |

`fundkit_deposit_address` verifies all four chains on all eight venues (32 of 32; WhiteBIT
`conditional`, the rest `native`) when the WhiteBIT file is imported and bound to the key. These are
synthetic fixtures: no route is shown production-ready by them, and no live WhiteBIT answer was seen.
A real WhiteBIT source whose USDT is held back, or whose amount is above the proven bound, holds with
the exact reason. In a session started from a card (no provisioning consent), routes into Gate and
WhiteBIT hold `PROVISIONING_NOT_AUTHORIZED`.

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
B's key never uses account A's rights, jurisdiction or contract pins, and a rotated key uses nothing
until the operator binds it.

**Rotation.** After an API key is rotated (or the Doppler config points at another account), the
operator reads that account's facts again for the new key, sets the record's `keyFingerprint` to the
new fingerprint (or adds a record for another account) and imports the file again. A plan prepared
with the old key is never sent with the new one: the plan profile's key must have the fingerprint
the plan was prepared with (`CREDENTIALS_CHANGED`), and the recipient's evidence must still be bound
to the key the recipient was read with.

**Legacy files.** A version 1 file (facts at the top level, bound to no key, as round 4 of this
change documented it) holds `OPERATOR_EVIDENCE_UNBOUND` and cannot be imported. To migrate: run
`fundkit evidence fingerprint <venue>`, move the facts into `accounts[0]` with a `binding`, set
`version` to 2, and import the file. A `withdrawable` section or a `withdrawLimit` left in a file is
not read ([withdrawable USDT](#withdrawable-usdt)); `key.addressAllowlist` is read
([sections](#sections-of-a-record)).

### Import into the session

A file is evidence only in a session the operator imported that exact file into:

```sh
fundkit evidence fingerprint whitebit   # the fingerprints of the keys this session holds
fundkit evidence import whitebit        # shows each record and the file's sha256; type its code
fundkit evidence status                 # what this session imported
```

`fundkit evidence import` must run in an interactive terminal (the code is read from the terminal,
never from stdin, argv or the environment). It shows every record (its key fingerprint, whether the
session holds that key now, roles, account) with every material fact fundkit would take as true:
the entity and jurisdiction, the key's withdrawal right, the withdrawal allowlist (on or off) and each
entry (network, address, memo), and each contract pin (network, direction, contract, explorer
origin), each with its source and time. It never prints a credential: a value equal to the API key
the session holds is shown as redacted, a field whose name looks like a credential is named with a
warning to remove it and its value is not shown, fields fundkit does not read are listed by name
only, and control or bidirectional characters are replaced. Then it shows the file's SHA-256, and
imports only after the operator types the first 8 hex digits of that digest. The session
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
| `entity` | WhiteBIT, both directions | `name` exactly `WhiteBIT.com`, `jurisdiction` one of the 249 assigned ISO 3166-1 alpha-2 codes (user-assigned, reserved or unassigned codes such as `ZZ`, `XK`, `EU`, `UK` hold `ENTITY_UNKNOWN`; WhiteBIT publishes no list of restricted jurisdictions, its compliance page refers to compliance@whitebit.com) outside the EEA (EU, IS, LI, NO) and TR, `source`, `checkedAt` | WhiteBIT's account verification (KYC) page for the platform and country; the compliance rule is WhiteBIT's compliance page | 90 days |
| `contracts[]` | WhiteBIT | one per `network` (`TRC20`, `BEP20`, `ERC20`, `TON`) and `direction` (`deposit`, `withdraw`): `contract` (must be the reference contract; the counterparty venue's own API must publish the same one on every route), `explorer` (the https page it was read on, which names the contract; a malformed percent escape names no page: `OPERATOR_EVIDENCE_INVALID`, naming the pin), `source`, `pinnedAt` | WhiteBIT's balances page, the chain icon next to the ticker, which opens the network's explorer (help articles [16546110583965](https://help.whitebit.com/hc/en-gb/articles/16546110583965) and [14857492129821](https://help.whitebit.com/hc/en-gb/articles/14857492129821): "check the network browser of each individual coin by clicking on the chain icon next to the ticker on the balances page") | 90 days |
| `key` | Gate and WhiteBIT as source | `withdraw` (`true` or `false`), `source`, `checkedAt`; WhiteBIT also `addressAllowlist`: `enabled` (`true` or `false`) and, when on, `entries[]` of `network`, `address` and `memo` (only when the address has one), each exactly as the destination's address answer shows it | the key's permissions on the venue's API key page (WhiteBIT: [whitebit.com/settings/api](https://whitebit.com/settings/api), permission `Withdraw`, per WhiteBIT's [security best practices](https://docs.whitebit.com/best-practices/security)); WhiteBIT's account allowlist on its Settings > Allowlist page ([help article 33181700172061](https://help.whitebit.com/hc/en-gb/articles/33181700172061), updated 2026-11-13: "if you add an address to the whitelist, you will only be able to withdraw funds to that address"). A `withdrawLimit` is not read: an operator-typed limit is not evidence | 30 days |

### Withdrawable USDT

WhiteBIT's withdrawable USDT is read live, automatically, never from the evidence file. The session
sends two fixed signed reads that ccxt 4.5.85 does not provide, `fundkit_typed_read`
([`lib/venues/typed-reads.mjs`](../lib/venues/typed-reads.mjs)), from the profile process that holds
the key. That process runs the pinned ccxt-mcp in fundkit's profile host
([`lib/session/ccxt-host.mjs`](../lib/session/ccxt-host.mjs)), so each read is signed by ccxt's own
WhiteBIT signer, on the account's own ccxt instance: the same key, the same host
(`https://whitebit.com/api/v4`), the same rate limiter and the same nonce counter as every other call
of that account. The host also sends that instance's signed requests one at a time, so a later nonce
never reaches WhiteBIT before an earlier one (WhiteBIT: "Ensure each nonce is larger than previous
requests"; ccxt keeps the counter per instance). One key can serve several profile processes of a
session at once (source, deposit-only, a plan's single-use profile), each with its own instance, so
before every signed WhiteBIT request the host also takes that key's turn from the session daemon
([`lib/session/signed-order.mjs`](../lib/session/signed-order.mjs)): one signed request per key at a
time across the session, in request order, signed above the highest nonce the key has used so far.
A turn is held only while one request is signed, sent and answered (never while a human answers a
form), is released when its process exits, is granted only by the daemon (a client's response with
a turn id is dropped), and a turn not granted within 60 s fails the request before anything is signed (verified with the pinned ccxt 4.5.85: a slow deposit-only address read
and a source's typed reads on one key never overlap, and their nonces strictly increase). The tool takes only `{account, read}` with a
listed read name: no path, method or parameter comes from the caller, and the session forwards it
only on a source profile of that venue (and on its plan profile, for the re-read). It runs only on
the pinned ccxt-mcp 0.1.3, ccxt 4.5.85 and MCP SDK 1.32.2, checked from their package manifests
(ccxt 4.5.85's own `version` constant reads `4.5.84`), otherwise `PIN_MISMATCH`.

The reads, in order, all signed POSTs:

1. `POST /api/v4/main-account/balance` without `ticker`
   ([reference](https://docs.whitebit.com/api-reference/account-wallet/main-balance), read
   2026-11-28): USDT `main_balance` M and `pending_deposit_amount` P, "Part of `main_balance` that
   comes from deposits credited before the network fully confirmed them. Tradable, but until
   confirmation completes it cannot be withdrawn". ccxt's own `fetchBalance` is not used: ccxt 4.5.85
   reports `main_balance`, held deposits included, as free, and drops `pending_deposit_amount`.
2. `POST /api/v4/main-account/withdrawable-balance`
   ([reference](https://docs.whitebit.com/api-reference/account-wallet/withdrawable-balance), read
   2026-11-28, no page date): `totalBalanceStable` T ("Total value of the main and trade balances, in
   a stable-coin equivalent"), `lockedBalanceStable` L, `availableBalanceStable` A ("Value that can
   still be withdrawn, in a stable-coin equivalent. Never negative.") and `assets` ("Free amount per
   currency, in that currency's own units"; "Currencies with neither a balance nor a hold are
   omitted").
3. The main balance again. M and P must be unchanged (`READS_DISAGREE` otherwise), so read 2 saw the
   same USDT holdings.

WhiteBIT: "Two limits apply at once — the free amount of the currency itself, shown in `assets`, and
the free value of the whole account, shown in `availableBalanceStable`. Whichever is smaller
decides." A withdrawal also debits the main balance. So a USDT amount X is withdrawable when (a)
X ≤ M − P, (b) X ≤ `assets.USDT` (absent: 0), and (c) the value of X is at most A.

fundkit never converts (c) with a rate, never takes a stable-coin equivalent as USDT and invents no
price. Instead it proves (c) from WhiteBIT's own figures: the M USDT on the main balance are part of
the balances that T values, and no balance has a negative value, so the value of M USDT is at most
T, and the value of one USDT at most T / M. Hence the value of X is at most X · T / M, and (c) holds
for every X ≤ A · M / T. The stable figures are decimal strings of limited precision, so fundkit
takes A one unit of its last printed digit lower and T one unit higher; whatever rounding WhiteBIT
applies, the exact figures lie inside:

- ulp is one unit of the figure's last printed digit, counted on the same trimmed text its value is
  read from: whitespace around a figure never adds a decimal place, and trailing zeros keep theirs
  (`"100.0000"` is finer than `"100.00"`). The same holds for OKX's quota figures.
- account bound = ⌊(A − ulp(A)) · M / (T + ulp(T))⌋, in every case. With nothing held back as printed
  (L = 0 and A = T) the margins still apply: a hold below the last printed digit prints as 0, so the
  bound stays below M, and no USDT is ever taken as one stable-coin unit. The whole main balance is
  therefore never proven withdrawable.
- figures that contradict each other are not read: A or L above T, L + A above T by more than their
  printed precision, or T printed as 0 while M or `assets.USDT` is positive (a positive USDT amount has
  a positive value). These hold `WITHDRAWABLE_UNREADABLE`.

Outcomes, all through `fundkit_transfer_prepare`:

| Case | Result |
|---|---|
| X ≤ min(M − P, `assets.USDT`) and X ≤ the account bound | `ready` (`conditional` only on the enrollment facts); the plan shows `withdrawable` and keeps every figure in `sourceFacts.withdrawable` |
| X above M − P or above `assets.USDT` (deposits held, too little USDT) | `INSUFFICIENT_BALANCE` |
| X within those, above the account bound | `WITHDRAWABLE_ACCOUNT_CAP_UNPROVEN`: not shown as withdrawable; a smaller amount, or the same once the deposits are confirmed, can be planned |
| a read fails or answers outside the documented shape (a non-string figure, A or L above T, L + A above T, T 0 with USDT held, P above M, no USDT entry on the main balance) | `WITHDRAWABLE_UNREADABLE` |
| M or P changed between reads 1 and 3 | `READS_DISAGREE` |

**WhiteBIT's own example**, the partially locked account (`totalBalanceStable` 795.738,
`lockedBalanceStable` 247.869, `availableBalanceStable` 547.869, `assets` `{"ETH": "0.1", "USDT":
"300"}`), on a main balance of 300 USDT with nothing pending: free USDT is 300, the account bound is
⌊547.868 · 300 / 795.739⌋ = 206.550640348154 USDT. 25 or 206.55 USDT are planned; 206.56 and 300
hold `WITHDRAWABLE_ACCOUNT_CAP_UNPROVEN`; 300.5 holds `INSUFFICIENT_BALANCE`. Tested offline through
the public tool and with the real pinned signer (`tests/test_venues.py`
`test_documented_partially_locked_example_has_a_provable_eligible_amount`,
`tests/test_real_ccxt_mcp.py` `RealVenueTests`).

**Before sending.** Through the plan profile, the three reads run again before the card and once more
after the approval. The plan's debit must still be within the free USDT and the account bound, or
nothing is sent (`SOURCE_RECHECK_FAILED`).

**What prepare cannot see.** WhiteBIT documents no read for these account states, so no plan can
show them: a daily or monthly withdrawal limit reached and the 72-hour withdrawal restriction after a
password or 2FA change (WhiteBIT refuses the withdraw request with `code: 0`; nothing moves, and the
result is `rejected`), and a destination blocked by compliance (accepted, then `AML_FROZEN` pending
review; found by `uniqueId` in the history). fundkit does not ask the operator to type a limit: a
typed limit is not evidence.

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
      "key": { "withdraw": true, "source": "whitebit.com/settings/api", "checkedAt": "<UTC>" }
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

### Transfer calculation

The native tools compute every figure in exact units of 1e-12 USDT (`lib/venues/calculation.mjs`).
A withdrawal amount `W` and the source's withdrawal fee `f` give one scenario per treatment of that
fee that is possible: on top (debit `D = W + f`, incoming `N = W`), included (`D = W`, `N = W − f`),
or, when the source does not confirm which (`unconfirmed`), both. Per scenario:

- destination deposit fee `d = b + ceil(r × N)`, charged on the incoming deposit `N`, rounded up once
  at 1e-12 USDT (`b` the fixed part, `r` the rate; KuCoin `depositFeeRate`, WhiteBIT's fixed fee,
  known zero on the others);
- credit `C = N − d`, total cost `D − C = f + d`.

Each scenario is computed first and the extrema are taken after: the largest cost is the worst
scenario's `f + d`, never the largest debit of one scenario less the smallest credit of the other.
No possible scenario may leave a nonpositive deposit or credit (`CREDIT_NOT_POSITIVE`). Example:
OKX (unconfirmed, `f = 0.4`) withdraws 40 into KuCoin at `r = 0.0275`: on top `N = 40`, `d = 1.1`,
`C = 38.9`, cost 1.5; included `N = 39.6`, `d = 1.089`, `C = 38.511`, cost 1.489. The plan shows a
destination fee of 1.089–1.1 USDT and a credit of 38.511–38.9.

- **Source debit** (`amountType: "debit"`): `W` is the debit ceiling less `f` (the ceiling itself
  when the fee is included), rounded **down** to the source step.
- **Target credit** (`"credit"`, `0 ≤ r < 1`): the incoming deposit must be at least
  `N* = ceil((T + b) / (1 − r))` in units (for integers, `N − b − ceil(rN) ≥ T` exactly when
  `N(1 − r) ≥ T + b`); `W = N*`, plus `f` when the fee may be included, rounded **up** to the step,
  and the forward calculation confirms that `W` reaches `T` in every scenario and the step before it
  does not. At `r = 0.9`, `T = 10`: Bybit (on top) 100, WhiteBIT (included, `f = 0.05`) 100.05, OKX
  (unconfirmed, `f = 0.02`) 100.02. `r ≥ 1` never reaches a positive target (`TARGET_UNREACHABLE`).
- **Network choice** when no network is named: a withdrawal amount by the smallest largest total
  cost, then the smaller largest debit; a debit by the largest guaranteed credit (the smallest over
  the scenarios), then the smaller largest debit; a target by the smallest largest debit, then the
  larger guaranteed credit. A KuCoin network with its fee unknown (a source debit only, with an empty
  tier fee) ranks after every eligible network with a known fee; among those, the largest guaranteed
  incoming deposit, then the smaller largest debit. Equal figures keep the order TRC20, BEP20, ERC20,
  TON. Example: OKX at 0.4 on BEP20 and 1 on TRC20 into WhiteBIT with fixed fees 1.1 and 0 costs 1.5
  against 1, so TRC20 is chosen.
- **The sealed calculation.** The plan stores the whole calculation (`calculation`: the inputs, the
  destination fee's kind, fixed part, rate, asset and basis, every scenario and the extrema), and the
  prepare result, the card and the status show the destination fee and the credit from it. Both
  rechecks recompute it from the plan's own amount, fees and fee record and require every stored
  figure to equal it (`PLAN_FIELDS` otherwise), then apply the fresh fee, memo flag, limits and route
  to the authorized `W`, never choosing another amount or network. After the approval the stored plan
  must still be the one the card showed. A plan without the record (written before it existed) is sent
  only when its figures equal what the contract gives (one expected fee where the fee cannot vary);
  otherwise prepare again.

### Address checks

- **EVM** (`BEP20`, `ERC20`): `0x` followed by exactly 40 hex characters. Digits all in lower
  case or all in upper case carry no checksum; mixed case must be exactly the
  [EIP-55](https://eips.ethereum.org/EIPS/eip-55) checksum (Keccak-256 of the lowercase digits),
  so a wrongly cased address fails. The format does not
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

  The agent cannot compute a CRC, a SHA-256 or a Keccak-256 by reading. For every address it runs
  exactly this command, which reads only its argument and prints `OK` or `FAIL`. This is the only
  program the skill lets the agent run ([rule 1](../SKILL.md#hard-rules)). Any other output, an
  error included, counts as `FAIL`:

  ```bash
  python3 -I -c '
  import base64, hashlib, re, sys
  a = sys.argv[1]; ok = False
  def keccak(m):
      R = [[0, 36, 3, 41, 18], [1, 44, 10, 45, 2], [62, 6, 43, 15, 61], [28, 55, 25, 21, 56], [27, 20, 39, 8, 14]]
      M = (1 << 64) - 1; rot = lambda v, n: ((v << n) | (v >> (64 - n))) & M if n else v; C = []; L = 1
      for _ in range(24):
          c = 0
          for j in range(7):
              c |= (L & 1) << ((1 << j) - 1); L = ((L << 1) ^ 0x71) & 255 if L & 128 else (L << 1) & 255
          C.append(c)
      m = bytearray(m) + b"\x01"; m += b"\x00" * (-len(m) % 136); m[-1] |= 0x80; s = [0] * 25
      for o in range(0, len(m), 136):
          for i in range(17): s[i] ^= int.from_bytes(m[o + 8 * i:o + 8 * i + 8], "little")
          for rc in C:
              d = [s[x] ^ s[x + 5] ^ s[x + 10] ^ s[x + 15] ^ s[x + 20] for x in range(5)]
              s = [s[i] ^ d[(i % 5 + 4) % 5] ^ rot(d[(i % 5 + 1) % 5], 1) for i in range(25)]; b = [0] * 25
              for x in range(5):
                  for y in range(5): b[y + 5 * ((2 * x + 3 * y) % 5)] = rot(s[x + 5 * y], R[x][y])
              s = [b[i] ^ (~b[(i % 5 + 1) % 5 + i // 5 * 5] & b[(i % 5 + 2) % 5 + i // 5 * 5]) for i in range(25)]; s[0] ^= rc
      return b"".join(v.to_bytes(8, "little") for v in s[:4])
  if re.fullmatch(r"0x[0-9a-fA-F]{40}", a):
      h = a[2:]; l = h.lower(); k = keccak(l.encode()).hex()
      ok = h in (l, h.upper()) or h == "".join(c.upper() if int(k[i], 16) >= 8 else c for i, c in enumerate(l))
  elif re.fullmatch(r"T[1-9A-HJ-NP-Za-km-z]{33}", a):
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
  | `0xdAC17F958D2ee523a2206206994597C13D831ec7` (USDT on Ethereum, contract, EIP-55) | `OK` |
  | `0xdac17f958d2ee523a2206206994597c13d831ec7` (the same, lower case: no checksum) | `OK` |
  | `0xDAC17F958D2ee523a2206206994597C13D831ec7` (one letter's case changed) | `FAIL`: checksum |

  These are format checks only. The address must still come from the raw row, and it must be the
  deposit address, never the token contracts above. Compare by the account an address names, not
  by its spelling: on TON the bounceable (`EQ…`), non-bounceable (`UQ…`) and standard-base64 forms
  of one account are the same account, and on EVM chains letter case does not change the account.
  An address that names a USDT contract in any encoding (on an EVM chain also the other EVM chain's
  USDT contract) holds `ADDRESS_IS_CONTRACT`. A contract field a venue returns matches the reference
  in any of these encodings (on TON also the raw `0:<64 hex>` form), never in a testnet encoding.
  fundkit's native flows apply exactly these rules (`lib/venues/addresses.mjs`); the raw TON form is
  never accepted as a recipient, because it has no checksum.

### Memo: absent versus empty

The memo is checked against the network's published flag (OKX, Bitget, KuCoin `needTag`; Gate
`is_tag`; WhiteBIT `is_memo`). Binance, Bybit and MEXC publish no flag, so
there the address row is the evidence. A flag is read only in the forms its venue documents: OKX
`needTag` a Boolean, Bitget `needTag` `"true"`/`"false"` (as on its live public row; a JSON boolean
is read the same), Gate `is_tag` `0`/`1`, KuCoin `needTag` a boolean, WhiteBIT `is_memo` a JSON
boolean. A missing flag or any other value (`null`, `"FALSE"`, `"1"` on Gate, `0` on OKX, `"false"`
on WhiteBIT) shows neither, so the address holds `MEMO_FLAG_UNKNOWN` at the address read, at prepare
and in both rechecks; it is never read as "no memo". No memo is concluded without such evidence.

**The flag is bound into the plan.** On these five venues the plan records the normalized flag
(`recipient.memoFlag`: the venue field and `required` true or false) apart from the memo and from the
network rule (TON). Both rechecks read it again: a flag that turned from true to false or back, even
with the same memo, is a new plan (`DESTINATION_RECHECK_FAILED`, `MEMO_FLAG_CHANGED`; before the card
no card opens, after the approval nothing is sent). Within one prepare or recheck the network row
carrying the flag is read twice, for the recipient and again for the deposit facts; on all five venues
the second read must show the same flag in the same documented forms, else `READS_DISAGREE` (another
value, a missing or a malformed flag: no plan, no card, nothing sent). Two documented forms of one
value (Bitget `"true"` and `true`) are the same flag. A memo the row returns while the flag says none is needed is kept, and
an unchanged flag keeps it.

- **Venues that put the memo field on every address row**: Binance `tag` (its reference example
  shows `"tag": ""`), Bybit `tagDeposit`, Bitget `tag`, KuCoin `memo`, Gate
  `payment_id`. `""` means none. A **missing** field is an incomplete response and holds, even
  on a chain without memos (verified offline on Binance).
- **Venues that add the field only when the currency needs it**: OKX (`tag`, `memo`, `pmtId` or
  `addrEx`), WhiteBIT (its reference: "Memo if currency requires memo"), MEXC (`memo`). A missing
  field means none when the published flag is false. It holds when the flag is true, on a
  MEXC TON row, which has no flag, and on a WhiteBIT TON address. OKX says each of its fields
  "will not be returned if the currency does not require" it ("Get deposit address"), so a
  returned OKX memo field that is empty (`""`, `addrEx: {"comment": ""}`, `addrEx: {}`) is a
  required memo that is missing: `MEMO_REQUIRED_MISSING`, whatever `needTag` says. `addrEx` ("deposit
  address attachment") is passed on only as `addrEx.comment` (TON's memo, sent as the withdrawal's
  tag); any other attachment key (`{"payment": "0012"}`, or `comment` with another key) holds
  `MEMO_ATTACHMENT_UNSUPPORTED` and is never dropped. No `addrEx` at all, with `needTag: false`, is no
  memo.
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
  reads and ccxt's unified `address` equal to it (`READS_DISAGREE`, naming the address or the tag). (A fundkit revision before these rules compared the list's `coin` with USDT and held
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
  into the plan, and a credit at or below it holds as contrary evidence. `busy: true` holds
  `DESTINATION_BUSY` at the address read, at prepare and in both rechecks, whether or not the row
  carries a `depositMin`. Binance documents `busy` only through the response example of
  `GET /sapi/v1/capital/config/getall`, as a JSON boolean on every network row (`"busy": false`), so
  only `false` shows a network that is not busy: a missing field or any other value (`"true"`,
  `"false"`, `0`, `1`, `null`, an object) shows nothing and holds `DESTINATION_FIELD_UNREADABLE`, in
  the same places.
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

### Bybit withdrawal maximum

Bybit's coin info ([reference](https://bybit-exchange.github.io/docs/v5/asset/coin-info), read
2026-11-29, no page date) documents `chains[].withdrawMax` as "The maximum amount that can be
withdrawn per transaction on this chain; -1 indicates no limit", and the row-level `remainAmount` as
"Deprecated field, please ignore". The native tools bound the amount by the chosen chain's
`withdrawMax` (`"-1"`: none) and do not read `remainAmount`. A missing, empty or other non-decimal
`withdrawMax` holds `SOURCE_FIELDS`; above it, `ABOVE_WITHDRAW_MAX`; both again at each recheck.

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
  present, hold. An empty `addrEx` or one with any key besides `comment` holds
  ([memo](#memo-absent-versus-empty)).
- `ctAddr` in the address row is a contract suffix. It must match the end of the reference
  contract, and the currency row's full `ctAddr` must equal it. The gated read is a second answer
  of the same endpoint, so its own row (`info`) must carry the same network's suffix too: BEP20 and
  ERC20 share one EVM address, and only the suffix tells the two rows apart.
- The unified `tag` is ccxt's reading of the raw memo; it must equal the raw memo exactly, unset
  (missing or `null`) only where the row carries none. A disagreement names the field (the
  unified address, `info.addr`, `info.chain`, the memo or the unified tag).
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

Two account types, two paths. The **native tools** (`fundkit_deposit_address`,
`fundkit_transfer_prepare`) read and send only on a Bitget **unified trading account (UTA)**, through
Bitget's UTA (v3) endpoints ([Bitget UTA reference](https://www.bitget.com/docs/catalog/account/account-settings),
read 2026-11-29), below. Bitget's classic docs call the classic account "in maintenance mode" and
document no answer that shows a classic account positively, so the native tools hold a classic
account and never take a failed v3 read as one. A **classic** account keeps the base's
[low-level guide](#bitget-classic-low-level-guide) through `fundkit_read` / `fundkit_write`.

| Step | Call | Check |
|---|---|---|
| key check | `call_implicit_get {"exchange":"bitget","account":"<alias>","method":"privateUtaGetV3AccountInfo"}` | `code` `00000`; report `permType`, `permissions` and `ips` as shown; `uta_mgt` is needed for the reads below; `withdraw` on a deposit-only profile is fine |
| account mode | `call_implicit_get {"exchange":"bitget","account":"<alias>","method":"privateUtaGetV3AccountSettings"}` | `code` `00000` and `data.accountMode` `unified` or `hybrid`; `upgrading` / `switching`: hold; a failure or anything else: hold, never classic |
| network data | `call_read_method {"exchange":"bitget","account":"<alias>","method":"fetchDepositWithdrawFee","args":["USDT"],"includeInfo":true}` (also works without a key) | `info.chains[]`: `chain`, `rechargeable`, `minDepositAmount`, `contractAddress`, `needTag` (the same row fields as UTA `GET /api/v3/market/coins`, which pinned ccxt does not define) |
| raw read (alone) | `call_implicit_get {"exchange":"bitget","account":"<alias>","method":"privateUtaGetV3AccountDepositAddress","params":{"coin":"USDT","chain":"<live id>"}}` | `<live id>` is the `chain` of the network-data row whose contract matched the reference (`TRC20`, `BEP20`, `ERC20`, `TON`); `code: "00000"`; `data.chain` is the same name in either case, `data.coin` is `USDT`; `address` nonempty; `tag` present (`null`: none) |
| source funds | `call_implicit_get {"exchange":"bitget","account":"<alias>","method":"privateUtaGetV3AccountFundingAssets","params":{"coin":"USDT"}}` | the USDT row's `available` (no row: 0) |

- The raw address method matches ccxt-mcp's address pattern, so it is itself funds-gated
  (`TIER_DISABLED` without `funds`). It is the only recipient read on Bitget. Do not use
  `fetchDepositAddress`: for the code `BEP20` ccxt 4.5.85 sends `chain=BSC` (its source comments
  `'BEP20': 'BEP20'` out as "different for BEP20"), and Bitget's live public coin list names the
  chain `BEP20`. With the raw read and the live id, Bitget BEP20 is a native destination
  (verified offline; the fixture rejects `chain=bsc`).
- **Chain name case.** Bitget's coin rows say `ERC20`, its UTA deposit-address example answers
  `"chain": "erc20"` and its withdrawal parameter reads "For example, erc20, trc20, etc. … The chain
  name can be obtained using the Get Coin Info API". fundkit takes only the same name in another case
  as the same chain; it maps no alias.
- **Outbound BEP20 still holds.** A withdrawal from Bitget is built by ccxt, which sends `BSC`,
  and overriding it with `params.chain` would be invisible in the form
  ([rule 4](../SKILL.md#hard-rules)). No source shows that Bitget accepts `BSC`. Bitget sources
  use TRC20, ERC20 or TON ([outbound table](exchanges.md#outbound-withdraw)).
- **Withdrawal.** `params {"uta": true, "accountType": "funding"}`: ccxt 4.5.85 builds
  `POST /api/v3/account/withdrawal` with `coin`, `address`, `chain`, `size`, `transferType`
  `on_chain`, `tag` and `accountType` `funding` (Bitget: "Account type to deduct from"), so only the
  funding account, whose `available` USDT the plan read, is debited.
- Memo: `tag`. `needTag` in the network data is the published flag (live TON: `false`).
- The endpoint returns one object, so it cannot show duplicates. A row for another chain or an
  empty address: hold.
- Landing wallet: not in the response. Bitget's UTA default deposit account is the funding account;
  a per-coin setting (`POST /api/v3/account/deposit-account`) can send it to the unified or OTC
  account, and no Bitget read shows that setting.

### Bitget classic (low-level guide)

The base's classic procedure, unchanged, through the low-level tools (`fundkit_read`,
`fundkit_write`) with the operator's own reading of each answer; the native tools never take it. The
session forwards these v2 reads with the same role limits as on the base: the key check on every
role, the address read only on a deposit-only profile after a successful key check, the withdrawal
only on a source profile after a key check and through the native form.

| Step | Call | Check |
|---|---|---|
| network data | `call_read_method {"exchange":"bitget","account":"<alias>","method":"fetchDepositWithdrawFee","args":["USDT"],"includeInfo":true}` (also works without a key) | `info.chains[]`: `chain`, `rechargeable`, `minDepositAmount`, `contractAddress`, `needTag` |
| key check | `call_implicit_get {"exchange":"bitget","account":"<alias>","method":"privateSpotGetV2SpotAccountInfo"}` | report `authorities` and `ips` as shown; an authority naming withdrawal is fine on a deposit-only profile (Bitget's classic withdrawal authority is `wwow`) |
| raw read (alone) | `call_implicit_get {"exchange":"bitget","account":"<alias>","method":"privateSpotGetV2SpotWalletDepositAddress","params":{"coin":"USDT","chain":"<live id>"}}` | `<live id>` is the `chain` of the network-data row whose contract matched the reference (`TRC20`, `BEP20`, `ERC20`, `TON`); `code: "00000"`; `data.chain` equals it, `data.coin` is `USDT`; `address` nonempty; `tag` a string |
| withdrawal (source) | `fundkit_write` `withdraw` with `params {"uta": false}` | only after the source profile's key check and the human's approval in the native form; outbound BEP20 holds as above (ccxt sends `chain=BSC`) |

- The mode is the operator's to verify (a classic account; the UTA mode read above answers on a UTA).
  fundkit does not infer classic from a failed v3 read, here or in the native tools.
- Landing wallet: not in the response; typically Spot.

## WhiteBIT

Native tools: [by venue](#native-tools-by-venue), always `conditional` on the
[operator evidence](#operator-evidence).

| Step | Call | Check |
|---|---|---|
| network data | `fundkit_typed_read` `usdtFees` and `usdtAsset` (GET `/api/v4/public/fee` and `/assets`, narrowed to the USDT rows inside the profile before ccxt-mcp serializes them; the full lists, as `call_implicit_get` `v4PublicGetFee` / `v4PublicGetAssets` return them, can exceed ccxt-mcp's 80000-character budget and arrive as a truncation marker) | fee: `"USDT (<NET>)"` with `ticker`, `is_depositable`, `is_withdrawal`, `is_api_withdrawal`, `withdraw.min_amount`, `withdraw.max_amount`, `withdraw.fixed`, `withdraw.flex`, `deposit.min_amount`; assets: `USDT.can_deposit`, `can_withdraw`, `networks.deposits`, `networks.withdraws`, `currency_precision`, `is_memo`; **no contract** in either |
| recipient read | `call_read_method {"exchange":"whitebit","account":"<alias>","method":"fetchDepositAddress","args":["USDT"],"params":{"network":"<NET>"},"includeInfo":true}` | only with provisioning consent ([above](#provisioning-reads)) and after the evidence checks; sends a signed `POST /api/v4/main-account/address` with `ticker` and `network` (verified offline with the pinned ccxt); `info.account.address`, `info.account.memo`, `info.required.minAmount`, `maxAmount`, `fixedFee`, `flexFee` |
| source amount (native tools) | `fundkit_typed_read {"account":"<alias>","read":"mainBalance"}`, `{"read":"withdrawableBalance"}`, then `mainBalance` again | the session's typed reads, signed on the account's own ccxt instance: `POST /api/v4/main-account/balance` (no `ticker`; `main_balance`, `pending_deposit_amount`) and `POST /api/v4/main-account/withdrawable-balance`; bounded as in [withdrawable USDT](#withdrawable-usdt) (verified offline with the pinned signer) |
| source balance (agent procedures) | `call_read_method {"exchange":"whitebit","account":"<alias>","method":"fetchBalance","params":{"account":"main"}}` | signed `POST /api/v4/main-account/balance`; ccxt's `free` is `main_balance`, held deposits included, so it is not a withdrawable amount. Not `type: main`: ccxt 4.5.85 strips `type` and then reads `/trade-account/balance` (verified offline) |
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
- **Key right.** WhiteBIT documents no read of a main-account key's permissions, so the key's
  withdrawal right is a one-time enrollment fact in the evidence file, in the record bound to the
  connected key; missing or stale holds (`SOURCE_KEY_RIGHT_UNKNOWN`). WhiteBIT documents no per-key
  address allowlist or withdrawal limit, and fundkit asks for no limit.
- **Allowlist.** WhiteBIT's allowlist is an account setting ([help article 33181700172061](https://help.whitebit.com/hc/en-gb/articles/33181700172061)): when it is on, WhiteBIT
  withdraws only to listed addresses, and it has no API read. So the record's key line states it
  once (`addressAllowlist.enabled`, and when on, each destination address the account withdraws to,
  network and memo included). Unknown holds `ALLOWLIST_UNKNOWN`; on without the recipient holds
  `RECIPIENT_NOT_ALLOWLISTED` before any card (verified offline: absent, non-boolean, empty list,
  listed on another network, different letter case, TON without its memo). The entry is an
  enrollment fact like the others (bound to the key, 30 days, re-checked before sending); a
  destination's address changes only when that venue gives a new one. ccxt 4.5.85 has no WhiteBIT
  account read either, so the record's account is what the operator states (`identity:
  operator-stated`); the key fingerprint is what ties it to the connection.
- **Withdrawable amount.** `main_balance` includes deposits that are still held back (WhiteBIT
  changelog, 2026-09-30: `pending_deposit_amount` is "the part of `main_balance` that is still held
  back"). The native tools read `pending_deposit_amount` and WhiteBIT's withdrawable-balance answer
  live, and bound the amount without a rate: [withdrawable USDT](#withdrawable-usdt).
- **Memo.** WhiteBIT adds `memo` only when the currency needs one ("Memo if currency requires
  memo"). `is_memo` must be a JSON boolean, `false` included: missing, `null`, a string (`"false"`)
  or a number holds `MEMO_FLAG_UNKNOWN`. A TON deposit needs a memo whatever the flag says, so a TON
  address without one holds, as does any chain while `is_memo` is true. A memo is kept exactly,
  leading zeros included.
- **Limits and fees, as WhiteBIT documents them** (docs.whitebit.com: asset-status-list, fee,
  get-cryptocurrency-deposit-address; read 2026-11-29, no page date). WhiteBIT publishes the same
  facts in up to three places, and every one that is present binds:
  - `min`: the public network limit `limits.deposit.<net>.min` ("the minimum applied to a crypto
    deposit on that network"; without network limits, the currency-level `min_deposit`), the fee
    row's `deposit.min_amount` and the address answer's `required.minAmount`. All present must be
    equal (`READS_DISAGREE`); none: unknown. That reconciled minimum binds the conservative credit,
    as before; the public ones (network limit or `min_deposit`, and `deposit.min_amount`) also bind
    the smallest incoming deposit before the fee. WhiteBIT says a deposit below the minimum is
    recorded as uncredited and canceled after 7 days if it stays below.
  - `d`: the fee row's `deposit.fixed` (`null`: "no fixed fee applies") must equal
    `required.fixedFee` (`READS_DISAGREE`); a missing `fixed` or `fixedFee` is not zero
    (`DEPOSIT_FEE_UNKNOWN`). Both flex fees must be present and zero: `deposit.flex` `null` or
    `{percent, min_fee, max_fee}`, `required.flexFee` `{percent, minFee, maxFee}`, the maximum fee
    optional in both. A percentage, a missing percent or minimum fee, or a flex value that is not
    such an object (a string, a list, `{}`) holds `DEPOSIT_FEE_UNKNOWN`.
  - Per-deposit maximum: the smallest of `limits.deposit.<net>.max`, the fee row's
    `deposit.max_amount` (optional: "absence typically indicates no upper limit applies") and
    `max_deposit` ("0 if unlimited"); `"0"` is none. It is a limit on the deposit itself, so it binds
    the largest incoming amount (what reaches the address before WhiteBIT's fee, in every scenario of
    the source's fee), not the credit: Bybit withdrawing 40 (fee on top) deposits 40 and, with a fixed
    fee of 1, credits 39; a cap of 39.5 holds `ABOVE_DEPOSIT_MAX`, 40 and above pass; an OKX
    withdrawal of 40 (fee 0.02, treatment unconfirmed) deposits 39.98 to 40, so 39.99 holds. `required.maxAmount` is not a cap: WhiteBIT says "Crediting a crypto
    deposit does not check this maximum".
  - As source: `withdraw.fixed` and `withdraw.flex` the same way (`SOURCE_FIELDS` when missing or
    malformed, `FEE_NOT_EXACT` for a percentage), the largest of `withdraw.min_amount`,
    `limits.withdraw.<net>.min` and `min_withdraw` (none published: `SOURCE_FIELDS`), and the
    smallest of `withdraw.max_amount` (optional), `limits.withdraw.<net>.max` and `max_withdraw`.

  If `required` is missing, hold. Every one of these is read again before the card and after the
  approval.

## MEXC

| Step | Call | Check |
|---|---|---|
| network data | `call_read_method {"exchange":"mexc","account":"<alias>","method":"fetchDepositWithdrawFee","args":["USDT"],"includeInfo":true}` | `info.networkList[]`: the row whose `netWork` is `TRX` / `BSC` / `ETH` / `TONCOIN`, with its `network` string, `depositEnable`, `contract`; no deposit minimum |
| key check | `call_implicit_get {"exchange":"mexc","account":"<alias>","method":"spotPrivateGetAccount"}` | the key signs; `canDeposit`, `canWithdraw` and `canTrade` are the **account's** flags (a recipient needs `canDeposit: true`; `false` holds `DEPOSIT_DISABLED`, anything else `ACCOUNT_DEPOSIT_UNKNOWN`) |
| key rights | `call_implicit_get {"exchange":"mexc","account":"<alias>","method":"spotPrivateGetApiKeyInfo"}` (the session adds this profile's own `accessKey`) | the **key's** rights: `status` `VALID`, `permissions`; the recipient read needs `SPOT_ACCOUNT_READ` and `SPOT_WITHDRAW_READ` (MEXC's deposit-address and network reads need it); further rights such as `SPOT_WITHDRAW_WRITE` are fine, since the profile never calls a write. A source needs `SPOT_WITHDRAW_WRITE` there and `canWithdraw: true` on the account |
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
  withdrawal. MEXC's official reference for `GET /api/v3/capital/config/getall` ("Query the currency
  information", <https://www.mexc.com/api-docs/spot-v3/wallet-endpoints/query-the-currency-information>,
  read 2026-11-29, no page date) lists `withdrawIntegerMultiple` in its response table as "Withdraw
  amount increment". So the field is the withdrawal amount increment; what is not documented is its
  encoding. ccxt sends the amount unrounded, so fundkit sends only an amount that is a whole multiple
  of the value, which fits every encoding (a whole multiple of a whole number has no decimals).
  `null`, `0` or a value that is not an exact decimal holds that network only
  ([outbound table](exchanges.md#outbound-withdraw)).
  - **Known (documented):** the meaning, "Withdraw amount increment" (response table). The same page's
    examples show `"withdrawIntegerMultiple": "18"` on two token rows (an earlier example showed
    `null`); pinned ccxt 4.5.85 does not read the field for MEXC (only in response comments), so ccxt
    applies no MEXC step. Binance's field of the same name is a step (`"0.00000001"`), which says
    nothing about MEXC.
  - **Uncertain (the encoding):** MEXC gives no unit or rounding rule. A fractional value
    (`0.000001`) can only be the increment itself. A whole number `n` (`1`, `8`, the example's `18`)
    reads either as the increment itself (a multiple of `n`) or as a count of decimal places (an
    increment of 10^−n; the example's `18` on token rows fits that reading better). A multiple of `n`
    is also a multiple of 10^−n, so fundkit requires the multiple, the stricter reading: an amount
    that fits only the decimal-places reading (25 with `n = 8`) holds `AMOUNT_STEP`, and a source
    debit or a target is rounded to a multiple of `n`. This is not relaxed until MEXC documents the
    encoding; no limit is loosened on an example.
- **Key and account facts are never reused.** `GET /api/v3/account` (`canDeposit`, `canWithdraw`)
  and `apiKeyInfo` (`status`, `permissions`) change without the key changing, so the native tools
  read them again on every `fundkit_deposit_address`, every prepare and both rechecks, also within
  one host.

## KuCoin

| Step | Call | Check |
|---|---|---|
| network data | `call_implicit_get {"exchange":"kucoin","method":"publicGetCurrenciesCurrency","params":{"currency":"USDT"}}` | `data.chains[]`: `chainId`, `isDepositEnabled`, `depositMinSize`, `contractAddress`, `needTag` (a required boolean of KuCoin's published v3 schema: missing or not a boolean holds `MEMO_FLAG_UNKNOWN`) |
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
- **Schema** ([KuCoin universal SDK spec](https://github.com/Kucoin/kucoin-universal-sdk/tree/main/spec/rest/entry),
  `openapi-spot.json`, read 2026-11-29). The chain's required fields include `needTag` ("Need for
  memo/tag or not") and exclude `maxWithdraw`, `maxDeposit` ("Maximum amount of single deposit (only
  applicable to Lightning Network)"), `depositMinSize`, `depositFeeRate` and `depositTierFee`. So:
  `needTag` missing or not a boolean holds (`MEMO_FLAG_UNKNOWN`), never "no memo"; an absent
  `maxWithdraw` or `maxDeposit` is no chain limit, while a value that is present binds (the
  account's own `withdrawals/quotas` `remainAmount` bounds every withdrawal anyway).
- **TON memo.** The address row's `memo` is "Address remark. If there's no remark, it is empty": a
  string on every row, `""` for none. KuCoin's live TON row (2026-11-29) has `needTag: true`, so a
  TON address with `memo: ""` holds `MEMO_REQUIRED_MISSING`, and a memo is kept exactly, leading
  zeros included.
- **Deposit fee.** KuCoin's v3 currency schema has two optional chain fields:
  `depositFeeRate` ("Deposit fee rate (some currencies have this param; the default is
  empty)") and `depositTierFee` (no description). Use `d = ceil(depositFeeRate × N)` on the
  incoming deposit `N` ([transfer calculation](#transfer-calculation)) only when the rate is a
  decimal and the tier fee is empty (absent, `null`, `""` or `[]`). Absent or empty, a tier fee, or a value that is
  not a decimal: `d` is unknown; a missing rate does not establish zero. On the live public read of
  2026-11-29 (`GET /api/v3/currencies`) no chain of any currency carries `depositFeeRate` (the
  address still verifies). No KuCoin read fundkit makes returns the account's deposit fee, and no
  venue statement that fixes it for every entity was found: an entity-specific term (for example
  KuCoin Australia's) is not taken for another entity, and fundkit takes no per-transfer value for
  it, and requires no fee page.
- **Unknown fee, source debit only** (owner rule, 2026-11-29). With the rate unset (absent, `null`
  or `""`) and no tier fee, `destination` answers `depositFee.status: "unknown"` (no value, no rate,
  never 0) instead of holding. `fundkit_transfer_prepare` then plans only `amountType: "debit"`: the
  source's fee, fee model and the debit within the ceiling are exact; the plan records `credit:
  {status: "unknown", min: null, max: null}`, `onChain` (the deposit reaching the address before
  KuCoin's fee) and `depositFeeNotice` (English and Russian: "Комиссия KuCoin неизвестна. Сумма
  зачисления не подтверждена." with the debit, the source fee and the route), shown in the chat
  before the card, on the card, in the result and in the status. A withdrawal amount (the default)
  or a target credit (`"credit"`) holds `DEPOSIT_FEE_UNKNOWN`. A tier fee, a rate that is set but not
  an exact decimal string (a JSON number included), and any unrelated failure hold as before.
- **Thresholds on the deposit amount.** KuCoin's `depositMinSize` ("Minimum deposit amount") and
  `maxDeposit` ("Maximum amount of single deposit") are read as limits on the deposit amount, which
  KuCoin's deposit records keep apart from the fee (`GET /api/v1/deposits`: `amount` "Deposit
  amount", `fee` "Fees charged for deposit"; account spec, read 2026-11-29). With the fee unknown,
  the deposit amount that could reach the address (`W` when the source's fee is on top, `W − f`
  when included, the lower of the two when unconfirmed) must reach the minimum (`BELOW_DEPOSIT_MIN`,
  inclusive) and the largest must stay within the cap (`ABOVE_DEPOSIT_MAX`); a malformed one holds.
  The same applies with a known rate: the minimum and the cap bind the deposit before KuCoin's fee
  (a 40 USDT Bybit debit deposits 39.7; with a 1 % rate the credit is 39.303, and a 39.5 cap
  holds `ABOVE_DEPOSIT_MAX`, at prepare and in both rechecks), and the credit after the fee must be
  positive (`CREDIT_NOT_POSITIVE`).
- **Rechecks.** Before the card and after the approval, a fee that became known (or unknown), a
  tier fee, a changed minimum or cap, or any other destination change sends nothing
  (`DESTINATION_RECHECK_FAILED`); a new prepare then plans with the known fee. Verified offline:
  rate `0` with no tier fee settles; a tier fee holds. KuCoin UTA accounts were not verified: hold.

## Gate

| Step | Call | Check |
|---|---|---|
| network data | `call_implicit_get {"exchange":"gate","method":"publicWalletGetCurrencyChains","params":{"currency":"USDT"}}` and `privateWalletGetWithdrawStatus` (above) | `chain`, `is_deposit_disabled`, `contract_address`, `is_tag`; `deposit` (fee) |
| key check | `call_implicit_get {"exchange":"gate","account":"<alias>","method":"privateAccountGetDetail"}` | report `ip_whitelist`, `key.mode`; the read has no permission fields, so the key scope rests on the setup record |
| raw read | `call_implicit_get {"exchange":"gate","account":"<alias>","method":"privateWalletGetDepositAddress","params":{"currency":"USDT"}}` | only with `provisioning: allowed` ([above](#provisioning-reads)); in `multichain_addresses`: exactly one row with the chosen `chain`, `obtain_failed: 0`; memo in `payment_id`; top-level `min_deposit_amount` |
| gated read | `call_read_method {"exchange":"gate","account":"<alias>","method":"fetchDepositAddress","args":["USDT"],"params":{"network":"<code>"},"includeInfo":true}` | when it succeeds: an address object (`BAD_RESPONSE` otherwise, never "no answer") on the requested `network`, a nonempty address and memo equal to the raw row's, and its own row (`info`, the latest raw data) the chain's row marked `obtain_failed` `0`/`"0"` with the same `address` and `payment_id`, that `payment_id` read as strictly as the raw row's (a string, `""` for none: missing, `null`, another type or whitespace holds) and the unified tag unset (missing, `null` as the pinned parser leaves it, or `""`) only for a raw `""`, otherwise exactly the memo (`READS_DISAGREE` otherwise; a row Gate did not obtain is never a recipient) |

- ccxt validates every entry of `multichain_addresses`. One entry with `obtain_failed: 1`
  made the gated read fail for every chain (verified offline). The raw read is itself
  funds-gated, so it then stands alone as the source, but only for that exact failure: ccxt-mcp
  0.1.3's `EXCHANGE_ERROR` with `type` `InvalidAddress` and ccxt 4.5.85's own `checkAddress`
  message for the first entry it rejects (`gate address is undefined` for a missing, `null` or
  empty address, which ccxt reads with `safeString`; otherwise `gate address is invalid or has
  less than 1 characters: "<address>"`), where that entry is another row marked `obtain_failed`
  `1` or `"1"`. A timeout, an unavailable venue, an authentication failure, any other code, type
  or message, and a rejected entry whose marker is missing or anything else hold with the read's
  own code (verified with the pinned parser in `RealVenueTests`).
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
