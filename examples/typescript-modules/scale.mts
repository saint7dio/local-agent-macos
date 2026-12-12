import { multiply } from './math.mts';
export const scale = (value: number, factor: number): number => multiply(value, factor) - 1;
