import { clsx, type ClassValue } from 'clsx';
import { twMerge } from 'tailwind-merge';

/** Combina classes Tailwind. */
export function cn(...entradas: ClassValue[]): string {
    return twMerge(clsx(entradas));
}
