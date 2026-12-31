# Third-party notices and provenance

The original MAP_PR_AI work was developed from the project-mapping tooling in [SKKKK](https://github.com/renesjelen/SKKKK), an MIT-licensed repository. The RC6 public preview is based on the integrated candidate source, not a live index or bundled runtime. The previously published G6 asset is byte-identical to the previous public snapshot; its license is unchanged. The original MIT notice is retained.

- AntV G6 5.1.1: bundled minified viewer dependency; verified byte-identical to package/dist/g6.min.js in the [official npm archive](https://registry.npmjs.org/@antv/g6/-/g6-5.1.1.tgz), whose package metadata declares MIT and includes LICENSE. SHA-256 `3e091a94fd08994a383ff34bfba256bb8e382e4be4042197a206d2ecc0957331`; the accompanying [MIT notice](projectmap/viewer/vendor/G6-LICENSE.txt) is retained next to its asset.
- Python dependencies declared in [pyproject.toml](pyproject.toml) are installed separately. Before publishing a distribution, inventory exact transitive versions, licenses and notices, and validate the licenses of language grammar binaries and bundled runtime components.
- BSL Atlas and Serena are external tools/integrations, not included in this repository. Credit their authors in the public project documentation.
- No native executables, precompiled grammars, runtime libraries, embeddings, model weights or project indexes are included in this source snapshot.

The bundled G6 artifact and its transitive notices still require final provenance/redistribution review. Do not publish a public binary release until that review is complete.
