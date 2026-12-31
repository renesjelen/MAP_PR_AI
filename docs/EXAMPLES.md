> RC6 Public Preview: for the current source distribution, evidence boundary and limits, see [release notes](releases/1.0.0-rc6.en.md). Earlier release-specific observations below remain historical.

# Bundled examples

[Русский](EXAMPLES.ru.md) · [Setup](QUICKSTART.md)

All examples shipped in this source repository are synthetic fixtures. Copy a demo to a separate directory before indexing or running it.

| Directory | Purpose |
|---|---|
| [onboarding](../examples/onboarding/) | Start an agent and find the cart calculation with map and decisions |
| [demo](../examples/demo/) | Small code/UI project for a graph and Markdown atlas |
| [polyglot](../examples/polyglot/) | Mixed-language examples, adapters and release profiles |
| [knowledge](../examples/knowledge/) | Documented decisions, manifests and code evidence |
| [versioned](../examples/versioned/) | Versioned routes and illustrative tests |
| [continuity](../examples/continuity/) | Work context and handoff |
| [comparison](../examples/comparison/) | Compare recorded observations between implementations |
| [memory](../examples/memory/) | Synthetic engineering decision and behavioral transfer example |
| [client](../client/) | Optional excerpt reader; original Russian guide assumes a portable build |

Run the MAP_PR_AI tests using `pytest -q tests`. The examples are independent applications/fixtures, not all intended to be collected by root-level pytest; some depend on application-specific libraries.
