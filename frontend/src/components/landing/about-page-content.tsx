import { HeroSection } from "@/components/landing/sections/hero-section";
import { FeaturedSection } from "@/components/landing/sections/featured-section";
import { FeaturesSection } from "@/components/landing/sections/features-section";
import { AgenciesSection } from "@/components/landing/sections/agencies-section";
import { TestimonialSection } from "@/components/landing/sections/testimonial-section";
import { FAQSection } from "@/components/landing/sections/faq-section";
import { CTASection } from "@/components/landing/sections/cta-section";

/**
 * Not lazy, and not in Suspense: those send each section apart from its place
 * in the page, and links to "#faq" and "#features" land before it gets there.
 */
export default function AboutPageContent() {
  return (
    <>
      <HeroSection />
      <FeaturedSection />
      <FeaturesSection />
      <AgenciesSection />
      <TestimonialSection />
      <FAQSection />
      <CTASection />
    </>
  );
}
