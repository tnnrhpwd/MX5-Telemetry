/* Live-reload client for the Android preview server (serve.py).
 *
 * The server watches the preview files and the Android token sources and pushes a
 * `reload` event over Server-Sent Events. Opening index.html straight from disk has no
 * server, so this quietly does nothing there.
 */
(function () {
  'use strict';
  if (!window.EventSource || location.protocol.indexOf('http') !== 0) {
    return;
  }
  var source = new EventSource('/__livereload');
  source.addEventListener('reload', function () {
    source.close();
    window.location.reload();
  });
  // EventSource reconnects on its own when the server restarts.
})();
