/** Colophon, palette swatches, and Wada Sanzo credit shared by every page. */
export function SiteFooter() {
  return (
    <footer>
      <p>
        StudyLoop is a single-user, local-first project. Provider keys stay server-side and are
        never sent to this page.
      </p>
      <p className="footer-meta">
        Read <code>README.md</code>, <code>ROADMAP.md</code>, and <code>docs/</code> in the
        repository for the full contracts and run commands.
      </p>
      <p className="colophon">
        <span className="swatches" aria-hidden="true">
          <span className="swatch swatch-accent" />
          <span className="swatch swatch-paper" />
          <span className="swatch swatch-ink" />
          <span className="swatch swatch-ivory" />
          <span className="swatch swatch-ok" />
          <span className="swatch swatch-amber" />
        </span>
        <span>
          Palette after Wada Sanzo, <cite>A Dictionary of Color Combinations</cite> (1933–34):
          Carmine Red, Sulpher Yellow, Black, Ivory Buff, Dusky Green, Hay&apos;s Russet.
        </span>
      </p>
    </footer>
  );
}
