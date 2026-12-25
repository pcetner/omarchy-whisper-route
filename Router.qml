import QtQuick
import Quickshell.Io

Item {
  id: root
  property var shell: null
  property string routeMode: "starting"
  property int remaining: -1
  property bool automatic: false
  property var order: ["cloud","offline_lite"]
  function save(enabled, modes) {
    if (!worker.running) { routeMode = "error"; return }
    order = modes.slice()
    automatic = enabled
    worker.write(JSON.stringify({enabled:enabled, order:modes}) + "\n")
  }

  Process {
    id: worker
    command: ["/usr/bin/python3", "-Bu", decodeURIComponent(Qt.resolvedUrl("route.py").toString().replace(/^file:\/\//, ""))]
    stdinEnabled: true
    running: true
    stdout: SplitParser {
      onRead: data => {
        if (data.length > 512) return
        let obj
        try { obj = JSON.parse(data) } catch (e) { return }
        if (!obj || !Array.isArray(obj.order) || obj.order.length < 1 || obj.order.length > 3 ||
            !obj.order.every(m => ["cloud","offline","offline_lite"].includes(m)) ||
            !["paused","cloud","offline","offline_lite","waiting","missing","busy","conflict","error"].includes(obj.mode) ||
            typeof obj.enabled !== "boolean" ||
            !Number.isInteger(obj.remaining) || obj.remaining < -1 || obj.remaining > 999999999) return
        root.routeMode = obj.mode
        root.automatic = obj.enabled
        root.remaining = obj.remaining
        if (root.order.join() !== obj.order.join()) root.order = obj.order
        watchdog.restart()
      }
    }
    onStarted: watchdog.restart()
    onExited: {
      root.routeMode = "error"
      watchdog.stop()
      retry.restart()
    }
  }
  Timer { id: retry; interval: 10000; onTriggered: worker.running = true }
  Timer { id: watchdog; interval: 95000; running: true; onTriggered: worker.signal(9) }
}
