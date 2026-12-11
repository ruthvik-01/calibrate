import { LandingActions } from "@/components/ui";
import { HowItWorksFlow } from "@/components/how-it-works-flow";

export default function Landing() {
  return <main className="landing">
    <section className="landing-hero container"><div><h1><span>Jobs and applications,</span><span className="hero-last-line">in one place.</span></h1>
      <LandingActions /></div>
    </section>
    <HowItWorksFlow />
  </main>;
}
