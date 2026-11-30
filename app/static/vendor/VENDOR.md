# Vendored code

## zxing.min.js

- **What:** ZXing barcode decoder for JavaScript, the minified UMD build of the `@zxing/library` package (exposes a global
  `ZXing`). Used as the scanner fallback for browsers without a built-in `BarcodeDetector` (iPhone Safari).
- **License:** Apache License 2.0 (ZXing and its JavaScript port, https://github.com/zxing-js/library).
- **Version:** not recorded in the file's header when it was added. Identify the copy by its checksum:
  `sha256 d7cc8f69dd70bdcf3ac00c9ae572bf2acb9f4132ba379c72df842e4db918652d` (336,008 bytes).
  When you replace it, write the exact package version here.
- **How it is loaded:** on demand by `app/static/js/scanner.js`, as a classic script from `/static/vendor/`, which the
  Content-Security-Policy (`script-src 'self'`) allows. It is precached by the service worker.
