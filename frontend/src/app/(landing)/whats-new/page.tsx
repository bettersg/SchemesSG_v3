import type { Metadata } from "next";
import WhatsNewPageContent from "@/components/landing/whats-new-page-content";
import { SCHEMES_SG_OG_IMAGE_URL, SEO_COPY } from "@/lib/seo";

export const metadata: Metadata = {
  title: SEO_COPY.whatsNewTitle,
  description: SEO_COPY.whatsNewDescription,
  alternates: {
    canonical: "/whats-new",
  },
  openGraph: {
    title: SEO_COPY.whatsNewTitle,
    description: SEO_COPY.whatsNewDescription,
    url: "/whats-new",
    siteName: SEO_COPY.productName,
    type: "website",
    images: [
      {
        url: SCHEMES_SG_OG_IMAGE_URL,
        alt: "Schemes.sg logo",
        width: 1200,
        height: 630,
      },
    ],
  },
};

export default function WhatsNewPage() {
  return <WhatsNewPageContent />;
}
