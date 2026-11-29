// The one human confirmation of a transfer plan.
//
// ccxt-mcp's own form (one required boolean `confirm`) does not show `params`, the plan id or the
// expiry, and some hosts cannot answer it at all: T3 Code fills an accepted form's content
// itself and cancels any form with a required field it cannot fill (a boolean without a default
// or enum). The broker therefore shows that same form to the human as a card with every plan
// field, the plan id and hash, and a single-option field T3 can fill (`decision: "approve"`),
// then maps the human's answer back. The text is unique per plan, so a host's "always allow"
// grant for one card never matches another transfer.
//
// The card's labels are fixed English. The agent explains the plan in the user's own language in
// the chat before the card opens; the card itself is never relabelled by host-supplied text.

import { exchangeLabel } from '../exchanges.mjs';
import { feeUnknown, minimumText, UNPUBLISHED_BASIS } from '../venues/minimum.mjs';

const LABELS = Object.freeze({
  title: 'Confirm transfer',
  until: 'valid until',
  route: 'Route',
  network: 'Network',
  contract: 'USDT contract',
  amount: 'Amount (withdrawal amount)',
  fee: 'Withdrawal fee',
  debit: 'Leaves the source',
  credit: 'Arrives',
  requested: 'Requested',
  onChain: 'Deposit amount',
  destinationFee: 'Destination deposit fee',
  recipient: 'Recipient address',
  recipientSource: 'read from your account',
  memo: 'Memo/tag',
  minimum: 'Destination minimum',
  none: 'none',
  params: 'Exact call',
  approve: 'Approve this exact transfer',
  once: 'One withdrawal only. Declining or closing this card sends nothing.',
});

function range(bounds) {
  return bounds.min === bounds.max ? bounds.max : `${bounds.min}–${bounds.max}`;
}

/**
 * The destination minimum on the card: the venue's figure with its field, or, when the venue
 * publishes none, the plan's own disclosure line (the same text the chat showed before the card).
 */
function minimumLines(plan) {
  const minimum = plan.destination?.minimum;
  if (!minimum) return [];
  if (minimum.basis === UNPUBLISHED_BASIS) return [minimum.notice];
  return [`${LABELS.minimum}: ${minimumText(minimum, plan.coin)}`];
}

/** What the request's amount meant, as the chat and the card show it. */
export function requestedText(plan) {
  const { type, value } = plan.requested ?? { type: 'withdraw', value: plan.amount };
  if (type === 'debit') return `at most ${value} ${plan.coin} leaves the source (source debit)`;
  if (type === 'credit') return `at least ${value} ${plan.coin} arrives (target credit)`;
  return `${value} ${plan.coin} withdrawal amount`;
}

/**
 * The credit on the card: the plan's range, or, when the destination's deposit fee is unknown, the word
 * unknown, the deposit amount before that fee, and the plan's own notice in English and Russian (the
 * same text the chat showed before the card). Never a number for an unknown credit.
 */
function creditLines(plan) {
  const l = LABELS;
  const to = exchangeLabel(plan.to);
  if (!feeUnknown(plan.destination?.depositFee)) {
    return [
      `${l.debit}: ${range(plan.debit)} ${plan.coin}; ${l.credit}: ${range(plan.credit)} ${plan.coin}`,
      `${l.destinationFee}: ${destinationFeeText(plan)}`,
    ];
  }
  return [
    `${l.debit}: ${range(plan.debit)} ${plan.coin}; ${l.credit}: unknown (${to} deposit fee unknown)`,
    `${l.onChain} (before ${to}'s deposit fee): ${range(plan.onChain)} ${plan.coin}`,
    plan.depositFeeNotice.en,
    plan.depositFeeNotice.ru,
  ];
}

/**
 * The destination's deposit fee as the chat, the status and the card show it, from the plan's sealed
 * calculation: its range, the kind (known zero, fixed, rate × the deposit) and the deposit it is charged on.
 */
export function destinationFeeText(plan) {
  const to = exchangeLabel(plan.to);
  const fee = plan.calculation?.destinationFee;
  if (feeUnknown(plan.destination?.depositFee)) return `unknown (${to} deposit fee unknown)`;
  if (!fee) {
    const expected = plan.destination?.depositFee?.expected;
    return typeof expected === 'string' ? `${expected} ${plan.coin}` : 'unknown';
  }
  let terms = 'known zero';
  if (fee.kind === 'fixed') terms = `fixed ${fee.fixed} ${fee.asset}`;
  else if (fee.kind === 'rate') terms = `rate ${fee.rate} × the deposit, rounded up`;
  else if (fee.kind !== 'zero') {
    terms = `fixed ${fee.fixed} ${fee.asset} + rate ${fee.rate} × the deposit, rounded up`;
  }
  return (
    `${range(fee)} ${fee.asset} (${to}: ${terms}; on the ${range(plan.calculation.incoming)} ${plan.coin} ` +
    `deposit reaching ${to})`
  );
}

/** A conditional plan names each operator fact it relies on: it is not an API field. */
function evidenceLines(plan) {
  if (!plan.conditions?.length) return [];
  return [
    'Relies on operator evidence (not API fields):',
    ...plan.conditions.map(
      (item) => `- ${exchangeLabel(item.venue)} ${item.fact}: ${item.value} (${item.at})`,
    ),
  ];
}

/** The card text: every immutable plan field, the plan id, its hash and the expiry. */
export function confirmationText(plan) {
  const l = LABELS;
  const from = exchangeLabel(plan.from);
  const to = exchangeLabel(plan.to);
  return [
    `${l.title} ${plan.planId} (${l.until} ${plan.expiresAt})`,
    `${l.route}: ${from} (${plan.sourceWallet.wallet}) → ${to}, ${plan.coin}`,
    `${l.network}: ${plan.network.label}; ${from} ${plan.network.sourceId} → ${to} ${plan.network.destinationId}`,
    `${l.contract}: ${plan.network.contract}`,
    ...(plan.requested && plan.requested.type !== 'withdraw'
      ? [`${l.requested}: ${requestedText(plan)}`]
      : []),
    `${l.amount}: ${plan.amount} ${plan.coin}`,
    `${l.fee}: ${plan.fee.value} ${plan.fee.asset} (${plan.fee.model})`,
    ...creditLines(plan),
    `${l.recipient} (${l.recipientSource} ${to}): ${plan.recipient.address}`,
    `${l.memo}: ${plan.recipient.memo ?? l.none}`,
    ...minimumLines(plan),
    ...evidenceLines(plan),
    `${l.params}: withdraw ${JSON.stringify(plan.args)}`,
    l.once,
    `plan hash ${plan.hash}`,
  ].join('\n');
}

export function confirmationSchema() {
  const l = LABELS;
  return {
    type: 'object',
    properties: {
      decision: { type: 'string', title: l.approve, enum: ['approve'], enumNames: [l.approve] },
    },
    required: ['decision'],
  };
}

/**
 * Whether ccxt-mcp's own form describes exactly the plan's withdrawal. Its message is
 * `Confirm: withdrawal on <exchange> (account "<alias>", LIVE)` followed by a JSON preview.
 */
export function previewMatchesPlan(message, plan) {
  if (typeof message !== 'string') return false;
  const start = message.indexOf('\n{');
  if (start < 0) return false;
  let preview;
  try {
    preview = JSON.parse(message.slice(start + 1));
  } catch {
    return false;
  }
  const header = message.slice(0, start);
  const { args } = plan;
  return (
    header.startsWith(`Confirm: withdrawal on ${plan.from} `) &&
    header.includes(`(account ${JSON.stringify(args.account)}, LIVE)`) &&
    preview.currency === args.code &&
    preview.amount === args.amount &&
    preview.destinationAddress === args.address &&
    (preview.tag ?? null) === (args.tag ?? null) &&
    preview.network === args.network &&
    preview.environment === 'live'
  );
}
