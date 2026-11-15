# Atlas M12 demo

Use the disposable benchmark browser at the printed loopback address. From the
repository root in PowerShell 7, run `pwsh -File infra/benchmark/run.ps1 -KeepStack`.
If the benchmark reports a quality failure, the stack remains available for
inspection. Use a synthetic email and password. Create a workspace named Demo.

1. Add the public RFC 9110 HTML URL
   `https://www.rfc-editor.org/rfc/rfc9110.html`. Wait for **Search index ready**.
   Search for `304 Not Modified` and open the response or precondition excerpt.
2. In the research desk, ask **Under what conditions does a server return 304
   Not Modified when processing If-None-Match?** Expect weak comparison, a
   false precondition on a match, and 304 for GET or HEAD. Other methods with a
   false precondition use 412. Reload, focus the citation button and press Enter.
   The source excerpt receives focus. Close it and verify focus returns.
3. Ask **Identify three important insights from RFC 9110. Explain each insight,
   why it matters, and cite its source.** Expect three separately supported
   insights with practical explanations. Reopen their excerpts after reload.
4. Upload two small PDFs with selectable text. Use `North Gate closes at 18:00
   on weekdays. Security patrol verifies closure by checking the latch.` and
   `North Gate closes at 20:00 on weekdays.` Select both in Research Runs. Ask
   **Compare the sources on weekday closing time for North Gate and how patrol
   verifies closure. Where do they disagree?** Expect a cited disagreement and
   the supported latch procedure. Reload and reopen the saved report citation.
5. Close the browser. Remove containers and their project network using the
   printed project name and the cleanup command in [performance](m12-performance.md).

See [system architecture](architecture.md) and [M12 measurements](m12-performance.md).
