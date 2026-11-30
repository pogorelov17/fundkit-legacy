// The public arguments of the native tools, checked against each tool's published input schema
// (lib/broker/tools.mjs) before anything is read: an unknown property (a misspelt `amount_type`), a value
// of another type, or an explicit null is refused, never ignored or read as absent. An absent property
// keeps its documented default. `coin` keeps its own refusal (UNSUPPORTED_COIN, case-insensitive USDT).

import { TOOL_DEFINITIONS } from './tools.mjs';
import { AMOUNT_TYPES } from '../venues/minimum.mjs';

export const NATIVE_TOOLS = Object.freeze([
  'fundkit_deposit_address',
  'fundkit_transfer_prepare',
  'fundkit_transfer_confirm',
  'fundkit_transfer_status',
]);

const SCHEMAS = new Map(
  TOOL_DEFINITIONS.filter((tool) => NATIVE_TOOLS.includes(tool.name)).map((tool) => [
    tool.name,
    tool.inputSchema,
  ]),
);
const NOTHING = 'Nothing was read or sent.';

export const AMOUNT_TYPE_MESSAGE =
  `amountType must be one of ${Object.keys(AMOUNT_TYPES).join(', ')} ` +
  `(${Object.entries(AMOUNT_TYPES)
    .map(([name, meaning]) => `${name}: ${meaning}`)
    .join('; ')}). ${NOTHING}`;

const squash = (name) => name.toLowerCase().replace(/[^a-z0-9]/g, '');

/**
 * Why `args` do not match the tool's schema, as an error body ({error, message, field}), or null.
 * `args` undefined is no arguments. A property whose value is undefined (not representable in JSON)
 * counts as absent.
 */
export function argsProblem(tool, args) {
  const schema = SCHEMAS.get(tool);
  if (!schema || args === undefined) return null;
  const invalid = (message, field) => ({ error: 'ARGS_INVALID', message: `${message}. ${NOTHING}`, field });
  if (args === null || typeof args !== 'object' || Array.isArray(args)) {
    return invalid(`${tool} takes one object of named arguments`, null);
  }
  const properties = schema.properties;
  for (const [field, value] of Object.entries(args)) {
    if (value === undefined) continue;
    if (!Object.hasOwn(properties, field)) {
      const near = Object.keys(properties).find((name) => squash(name) === squash(field));
      return invalid(
        `${tool} has no argument ${JSON.stringify(field)}${near ? ` (did you mean ${near}?)` : ''}; ` +
          `its arguments are ${Object.keys(properties).join(', ')}`,
        field,
      );
    }
    if (field === 'coin') continue;
    if (field === 'amountType') {
      if (typeof value !== 'string' || !Object.hasOwn(AMOUNT_TYPES, value)) {
        return { error: 'AMOUNT_TYPE_INVALID', message: AMOUNT_TYPE_MESSAGE, field };
      }
      continue;
    }
    const spec = properties[field];
    if (spec.type === 'string' && typeof value !== 'string') {
      return invalid(
        `${field} must be a string${field === 'amount' ? ' with a decimal number, e.g. "300"' : ''}, not ` +
          `${value === null ? 'null' : Array.isArray(value) ? 'a list' : typeof value}`,
        field,
      );
    }
    if (spec.enum && !spec.enum.includes(value)) {
      return invalid(`${field} must be one of ${spec.enum.join(', ')}`, field);
    }
  }
  return null;
}
