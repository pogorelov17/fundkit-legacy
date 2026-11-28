// WhiteBIT: a venue the native tools hold before any read, in both directions, with the exact
// reasons and the supported workflow (references/recipients.md#whitebit).
//
// - As destination: no WhiteBIT API (assets, fee, address) publishes the USDT token contract, so a
//   native read cannot show that the address is for USDT on the chosen chain. The documented agent
//   procedure uses the operator's one-time contract reading pinned in the setup record, plus an
//   entity line (WhiteBIT restricts USDT for the EEA and Turkey). The native tools do not read the
//   setup record. The address read itself may create an address (provisioning). So the hold comes
//   before any read: nothing is created for a route that would hold anyway.
// - As source: WhiteBIT's main balance read returns `main_balance` only, which WhiteBIT does not
//   document as the amount available to withdraw, and ccxt 4.5.85 has no WhiteBIT key read, so the
//   key's withdrawal right is not visible either. The supported alternative is the manual
//   withdrawal sheet in WhiteBIT's UI (SKILL.md 2.9), with B's recipient still read natively.

import { hold } from './hold.mjs';

const DESTINATION_REASON =
  'No WhiteBIT API publishes the USDT token contract (assets, fee and address responses have none), so ' +
  'fundkit cannot verify natively that a WhiteBIT address is for USDT on this chain. The documented agent ' +
  "procedure uses the operator's pinned contract and entity line from the setup record " +
  '(references/recipients.md#whitebit); the native tools do not read that record. Nothing was read, and no ' +
  'address was created (the WhiteBIT address read may create one).';

const SOURCE_REASON =
  "WhiteBIT's balance read shows only main_balance, which WhiteBIT does not document as the amount available " +
  'to withdraw, and WhiteBIT has no key read, so neither the available amount nor the withdrawal right is ' +
  "visible. Use the manual withdrawal sheet in WhiteBIT's UI (SKILL.md 2.9); the recipient on the other " +
  'exchange is still read natively. Nothing was read.';

export const whitebit = {
  exchange: 'whitebit',
  label: 'WhiteBIT',
  supportedNetworks: ['TRC20', 'BEP20', 'ERC20', 'TON'],
  /** Checked before any credentials or read. */
  destinationHold: { code: 'CONTRACT_NOT_PUBLISHED', detail: DESTINATION_REASON },
  sourceHold: { code: 'SOURCE_BALANCE_NOT_VISIBLE', detail: SOURCE_REASON },

  async keyCheck() {
    return { method: null, rights: null, note: 'ccxt 4.5.85 has no WhiteBIT key read' };
  },
  canWithdraw() {
    return false;
  },
  async recipient() {
    throw hold(this.destinationHold.code, this.destinationHold.detail);
  },
  async destination() {
    throw hold(this.destinationHold.code, this.destinationHold.detail);
  },
  async source() {
    throw hold(this.sourceHold.code, this.sourceHold.detail);
  },
  withdrawArgs() {
    throw hold(this.sourceHold.code, this.sourceHold.detail);
  },
};
