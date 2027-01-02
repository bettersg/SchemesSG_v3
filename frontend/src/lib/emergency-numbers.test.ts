import { describe, expect, it } from "vitest";
import { givesCrisisNumber, givesOneEmergencyNumber } from "./emergency-numbers";

describe("givesOneEmergencyNumber (#574)", () => {
  it.each([
    "If you're in immediate danger, call **999**.",
    "In an emergency, call the police (999) or SMS 70999.",
    "Police 24/7 hotline: 999",
    "For medical emergencies call 995, or 1777 if it is not an emergency.",
    "Call [995](tel:995) for an ambulance.",
    "[Call the police](tel:999)",
    "| SOS | 1767 |\n| Police | 999 |",
    "SOS: 1767\n999: Police",
    "Police: 999 1800 255 0000",
    "若有人正处于即时危险，请拨打999。",
    "如有生命危险，请拨**995**叫救护车。",
    "如有即时危险，请拨打SCDF995。",
    "Police**999**",
    "请拨打**995**SCDF叫救护车。",
    "网址：https://example.test/apply，紧急时请拨打999报警。",
    "Jika anda dalam bahaya, hubungi 999.",
    "உடனடி ஆபத்து என்றால் 999-ஐ அழைக்கவும்.",
    "You may get $995 a month. If you feel unsafe, call 999.",
    "The office is at Blk 999 Jurong West. For an ambulance, call 995.",
  ])("is true when only one is given: %s", (answer) => {
    expect(givesOneEmergencyNumber(answer)).toBe(true);
  });

  it.each([
    "Call **999** for the police, or **995** for an ambulance or fire.",
    "Emergency: 999/995",
    "报警请拨打999，救护车或火警请拨打995。",
    "Hubungi 999 untuk polis atau 995 untuk ambulans.",
    "காவல்துறைக்கு 999, ஆம்புலன்ஸுக்கு 995.",
  ])("is false when both are given: %s", (answer) => {
    expect(givesOneEmergencyNumber(answer)).toBe(false);
  });

  it.each([
    "Here are two rental schemes that may help.",
    "$995",
    "S$ 999 a month",
    "**$995** or $**995**",
    "SGD 995",
    "RM995",
    "1,995",
    "995,000",
    "995.50",
    "$500-995",
    "995 dollars",
    "每月995元",
    "每月 **995** 新元",
    "995 வெள்ளி",
    "Blk 999",
    "Blk. 995 Jurong West",
    "Block 999 Toa Payoh",
    "Blok 995",
    "大牌999",
    "புளோக் 999",
    "995 Upper Changi Road",
    "999A Bukit Timah Rd",
    "995 Jalan Besar",
    "#12-995",
    "Since 1999",
    "SMS 70999",
    "6999 1234",
    "6123 4995",
    "1800-995-1234",
    "1800 2744 999",
    "+65 9995 9990",
    "Freephone 1800 995 1234",
    "https://example.test/schemes/995",
    "[Apply](https://example.test/apply?id=999)",
  ])("is false for other numbers: %s", (answer) => {
    expect(givesOneEmergencyNumber(answer)).toBe(false);
  });
});

describe("givesCrisisNumber (#561)", () => {
  it.each([
    ["Jika anda dalam bahaya, hubungi 999.", true],
    ["报警请拨打999，救护车或火警请拨打995。", true],
    ["I'm so sorry about your dad. You can call **SOS at 1767** at any time.", true],
    ["இப்போது ஒருவரிடம் பேச **National Mindline: 1771** என்ற எண்ணில் அழைக்கலாம்.", true],
    ["Call SOS at 1-767.", true],
    ["Helpline: [1800 777 0000](tel:18007770000)", true],
    ["每月995元", false],
    ["WhatsApp 9151 1767", false],
    ["Here are two rental schemes that may help.", false],
  ])("%s: %s", (answer, gives) => {
    expect(givesCrisisNumber(answer)).toBe(gives);
  });
});
