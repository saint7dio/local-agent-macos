import { scale } from './scale.mts';
// Absichtlicher Fehler für den zweiten Arbeitsschritt.
export const score = (value: number, factor: number, bonus: number): number => scale(value, factor) - bonus;
