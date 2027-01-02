const MARKS_AND_WEB_ADDRESSES = /[*_`]|(?:https?:\/\/|www\.)[\w./?=&%#~+:-]+/g;

// What makes 999 or 995 part of a longer number, an amount or an address instead.
const NOT_AFTER = [
  String.raw`\d`,
  String.raw`\d[,.\-‐-–]`,
  String.raw`\d{4} `,
  String.raw`(?:\$|SGD|USD|RM|新币|坡币)\s?`,
  String.raw`(?:[Bb]lk\.?|BLK|[Bb]lock|[Bb]lok|大牌|புளோக்|பிளாக்)\s?`,
].join("|");
const NOT_BEFORE = [
  String.raw`\d|[A-Za-z]\b`,
  String.raw`[,.\-‐-–]\d`,
  String.raw`\s?(?:dollars|dolar|元|新元|新币|坡币|块|வெள்ளி|டாலர்)`,
  String.raw`(?: [A-Z][a-z]+)+ (?:Road|Rd|Street|St|Avenue|Ave|Drive|Dr|Crescent|Cres|Lane|Way|Close|Place|Walk|Link)\b`,
  String.raw` (?:Jalan|Lorong)\b`,
].join("|");
const EMERGENCY_NUMBER = new RegExp(`(?<!${NOT_AFTER})(?:999|995)(?!${NOT_BEFORE})`, "g");

const emergencyNumbers = (answer: string) =>
  new Set(answer.replace(MARKS_AND_WEB_ADDRESSES, "").match(EMERGENCY_NUMBER));

/** Whether an answer, in any language, gives 999 (police) or 995 (ambulance, fire) but not both. */
export function givesOneEmergencyNumber(answer: string): boolean {
  return emergencyNumbers(answer).size === 1;
}

/** Whether an answer, in any language, gives 999, 995 or both. */
export function givesEmergencyNumber(answer: string): boolean {
  return emergencyNumbers(answer).size > 0;
}
