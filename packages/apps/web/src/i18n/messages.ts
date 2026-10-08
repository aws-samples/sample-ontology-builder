/**
 * A translation has every message the Korean one has, and nothing else: a missing or
 * stray key fails the build. English may add a `_one` form beside a counted message
 * (i18next picks it for a count of 1); Korean and Japanese have no plural forms.
 */
export type Messages<T> = {
  -readonly [K in keyof T]: T[K] extends string ? string : Messages<T[K]>;
} & { [plural: `${string}_one`]: string };
