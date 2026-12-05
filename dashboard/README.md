# Dashboard

The Angular 22 front end for Supplier Risk Copilot (standalone components, signals, Angular Material). It reads saved runs from the FastAPI app, proxying `/api` to `localhost:8000` (see `proxy.conf.json`).

```bash
npm install
npm start                     # http://localhost:4200 (start the API first, or use ../scripts/dev.sh)
npx ng test --watch=false
npx ng build
```

See the [main README](../README.md) for the full project.
