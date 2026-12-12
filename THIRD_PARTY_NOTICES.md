# Third-party notices

Ship Gate's own code carries no licence grant (see the Licence section of the [README](README.md)). The parts below are other people's work. Each keeps its own licence.

## Code adapted into this repo

### QR Code generator, Project Nayuki (MIT)

`ship-gate/packages/web-console/src/qr.ts` is a small TypeScript port of parts of Project Nayuki's QR Code generator library (https://www.nayuki.io/page/qr-code-generator-library): the codeword count, the Reed-Solomon steps, the block interleave, the format and version bits and the module placement follow that library. It is cut down to byte mode, error correction level M and versions 1 to 10.

```
Copyright (c) Project Nayuki. (MIT License)
https://www.nayuki.io/page/qr-code-generator-library

Permission is hereby granted, free of charge, to any person obtaining a copy of
this software and associated documentation files (the "Software"), to deal in
the Software without restriction, including without limitation the rights to
use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of
the Software, and to permit persons to whom the Software is furnished to do so,
subject to the following conditions:
- The above copyright notice and this permission notice shall be included in
  all copies or substantial portions of the Software.
- The Software is provided "as is", without warranty of any kind, express or
  implied, including but not limited to the warranties of merchantability,
  fitness for a particular purpose and noninfringement. In no event shall the
  authors or copyright holders be liable for any claim, damages or other
  liability, whether in an action of contract, tort or otherwise, arising from,
  out of or in connection with the Software or the use or other dealings in the
  Software.
```

## Test data kept in the repo

- `ship-gate/backend/tests/data/esbuild-0.28.2/`: files from the npm package `esbuild@0.28.2` (MIT, Copyright (c) 2020 Evan Wallace; full text in that folder's `LICENSE.md`). Used as scan input. The tests never run it.
- `ship-gate/eval/` recordings: responses from the public npm registry and OSV.dev, kept so the tests can replay them offline.

## Fonts

- Geist and Geist Mono (SIL Open Font License 1.1). Loaded from Google Fonts by the console and the phone page. No font file is in the repo.

## Runtime dependencies (installed by the package managers, not copied into the repo)

| Part | Package | Licence |
| --- | --- | --- |
| Backend | FastAPI, Pydantic, PyYAML, pytest | MIT |
| Backend | Uvicorn, websockets, HTTPX | BSD 3-Clause |
| Backend, optional extras | google-genai, google-cloud-logging, google-cloud-firestore, google-adk | Apache 2.0 |
| Backend, pulled in by google-adk (in the image) | opentelemetry-sdk, opentelemetry-semantic-conventions, python-multipart, watchdog | Apache 2.0 |
| Backend, pulled in by google-adk (in the image) | aiosqlite, attrs, graphviz (the Python wrapper only), jsonschema, jsonschema-specifications, referencing, rpds-py | MIT |
| Backend, pulled in by google-adk (in the image) | Authlib, joserfc, python-dotenv | BSD 3-Clause |
| Console | React, React DOM | MIT |
| Android shell | Expo and its modules (`expo-keep-awake`, `expo-linking`, `expo-status-bar`, `expo-splash-screen`, `expo-system-ui`), React Native, react-native-webview, react-native-safe-area-context | MIT |

Build and lint tools (Vite, TypeScript, ESLint and their plugins, setuptools) are used only to build and check the code. Their exact versions are in `ship-gate/backend/uv.lock` and the `package-lock.json` files.

The icons are SVG path strings written in this repo (`ship-gate/packages/web-console/src/icons.tsx` and the phone page), not an icon library.
