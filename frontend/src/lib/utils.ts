import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

// converts a string which could be an array or a single value into an array
export const parseArrayString = (
  arrstr: string | string[] | undefined,
): string[] | undefined => {
  if (!arrstr || arrstr == "") {
    return undefined;
  } else if (typeof arrstr === "string") {
    return [arrstr];
  }
  return arrstr;
};

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export const capitalize = (str: string) =>
  str
    .split(" ")
    .map((s) => s.charAt(0).toUpperCase() + s.slice(1).toLowerCase())
    .join(" ");

/** The website an address belongs to, such as "sgenable.sg". Empty when it is not a web address. */
export function siteOf(href: string): string {
  try {
    return new URL(href).hostname.replace(/^www\d?\./, "");
  } catch {
    return "";
  }
}
