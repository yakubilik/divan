/** The panel as the daemon serves it — `src/main.tsx`, unchanged — over the
 *  pretend computers of `load-daemon.ts`, which has to come first: its socket
 *  and its storage are in place before the panel's modules read either.
 *
 *  Built and driven by `scripts/test-load-steady-ui.mjs`. */
import './load-daemon';
import '../src/main';
