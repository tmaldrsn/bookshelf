// Applies the saved Light/Dark choice before first paint (loaded in <head>, no defer, so there is no flash).
try { var t = localStorage.getItem('theme'); if (t === 'light' || t === 'dark') document.documentElement.dataset.theme = t; } catch (e) { /* storage blocked */ }
