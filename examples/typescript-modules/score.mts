import { scale } from './scale.mts';
import { bonus } from './bonus.mts';
export const score = (value: number, factor: number): number => scale(value, factor) - bonus;
