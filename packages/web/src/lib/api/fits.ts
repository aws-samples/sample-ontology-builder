/**
 * How a screen type is checked against the API's (drift.ts): every field the screen reads
 * is one the API sends, of a type the API's value fits. A field renamed, retyped, made
 * nullable or made optional in the API fails the build, named by its path. The screen may
 * leave fields out, narrow a type (a status's values) or widen one (an operator read as a
 * string), and may take a null the API never sends.
 *
 * A field the API's schema marks optional is one whose default is null (a default of
 * another value is in the schema, and its field is required in schema.gen.ts). The API
 * sends it: a response is its model serialized whole, with no exclude_unset, exclude_none
 * or exclude_defaults. So the screen reads it as present, and takes its null. An optional
 * field that cannot be null is one the API may leave out, and the screen takes it missing.
 */

/** The same type as each other: each holds the other's values. */
type Same<A, B> = [A] extends [B] ? ([B] extends [A] ? true : false) : false;

/** A pair of object types already being compared further out (`Seen`, a union of
 * [Screen, Api]): a type holding itself (a metric's proposed metric) is compared once. */
type Within<Seen, Screen, Api> = true extends (
  Seen extends [infer S, infer A] ? (Same<S, Screen> extends true ? Same<A, Api> : false) : false
)
  ? true
  : false;

/** Why the API's value at `At` does not fit the screen's type of it; never when it does. */
type Misfit<Screen, Api, At extends string, Seen> = unknown extends Api
  ? never
  : null extends Api
    ? null extends Screen
      ? Shape<NonNullable<Screen>, NonNullable<Api>, At, Seen>
      : `${At}: the API may send null`
    : undefined extends Api
      ? undefined extends Screen
        ? Shape<NonNullable<Screen>, NonNullable<Api>, At, Seen>
        : `${At}: the API may leave it out`
      : Shape<NonNullable<Screen>, NonNullable<Api>, At, Seen>;

/** Lists by their items, objects by their fields, and any other value by its type: the
 * screen's narrower or wider, never another. */
type Shape<Screen, Api, At extends string, Seen> = [Api] extends [readonly (infer Item)[]]
  ? [Screen] extends [readonly (infer Read)[]]
    ? Misfit<Read, Item, `${At}[]`, Seen>
    : `${At}: the API sends a list`
  : [Api] extends [object]
    ? [Screen] extends [object]
      ? Within<Seen, Screen, Api> extends true
        ? never
        : Misfits<Screen, Api, `${At}.`, Seen | [Screen, Api]>
      : `${At}: the API sends an object`
    : [Screen] extends [Api]
      ? never
      : [Api] extends [Screen]
        ? never
        : `${At}: the API sends another type`;

/** Each field of `Screen` the API does not send, or sends in a type that does not fit. */
type Misfits<Screen, Api, At extends string = '', Seen = [Screen, Api]> = {
  [K in keyof Screen & string]-?: K extends keyof Api
    ? Misfit<Screen[K], Api[K], `${At}${K}`, Seen>
    : `${At}${K}: the API has no such field`;
}[keyof Screen & string];

/** `true` only when every field of `Screen` is one the API's type has, of a type that fits. */
export type Fields<Screen, Api> = [Misfits<Screen, Api>] extends [never]
  ? true
  : { misfits: Misfits<Screen, Api> };

export function fieldsOf<Screen, Api>(ok: Fields<Screen, Api>): Fields<Screen, Api> {
  return ok;
}
