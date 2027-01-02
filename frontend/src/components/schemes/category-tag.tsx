import { useLingui } from "@lingui/react/macro";
import { getSchemeCategoryChipClassName } from "@/lib/design-system/categories";
import { termLabel } from "@/lib/design-system/term-labels";

type Size = "sm" | "md";

interface CategoryTagProps {
  label: string;
  size?: Size;
  className?: string;
}

const SIZE_CLASSES: Record<Size, string> = {
  sm: "text-[10px] px-2 py-0.5 font-semibold",
  md: "text-[11px] px-2.5 py-0.5 font-semibold",
};

export default function CategoryTag({
  label,
  size = "sm",
  className,
}: CategoryTagProps) {
  const { i18n } = useLingui();
  // The colour comes from the English label, the text from its translation.
  const { text, lang } = termLabel(i18n, label);
  return (
    <span
      lang={lang}
      className={getSchemeCategoryChipClassName(
        label,
        `max-w-full rounded-2xl whitespace-normal wrap-anywhere ${SIZE_CLASSES[size]} ${className ?? ""}`,
      )}
    >
      {text}
    </span>
  );
}
