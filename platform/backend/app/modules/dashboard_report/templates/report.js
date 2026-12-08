/* Draws the report's charts and maps inside the printing browser.
   Same rules as the portal (docs/dashboard-frontend-guide.md §7–8), for paper:
   no tooltips, no clicks, no animation. Mark colours are used as sent.
   Sets window.reportReady when everything is drawn (printer.py waits for it). */
(function () {
  "use strict";
  var data = JSON.parse(document.getElementById("report-data").textContent);
  var css = getComputedStyle(document.documentElement);
  var ink = (css.getPropertyValue("--ink") || "#1B2A2E").trim();
  var rule = (css.getPropertyValue("--rule") || "#C9D6D2").trim();
  window.reportErrors = 0;

  window.Apex = {
    chart: { fontFamily: "Work Sans, Noto Sans Devanagari, Arial, sans-serif", foreColor: ink, animations: { enabled: false },
             toolbar: { show: false }, zoom: { enabled: false }, redrawOnParentResize: false },
    colors: data.palette,
    grid: { borderColor: rule },
    tooltip: { enabled: false },
    states: { hover: { filter: { type: "none" } }, active: { filter: { type: "none" } } }
  };

  function fmtNum(v) {
    if (v === null || v === undefined || isNaN(v)) return "";
    return Number(v).toLocaleString("en-IN", { maximumFractionDigits: Math.abs(v) >= 100 ? 0 : 1 });
  }

  function apexOptions(panel) {
    var o = JSON.parse(JSON.stringify(panel.option));
    var n = o.nimbli || {};
    delete o.nimbli;
    var pt = function (w, s, i) { return ((w.config.series[s] || {}).data || [])[i] || {}; };
    if (n.labels) {
      o.dataLabels = Object.assign({}, o.dataLabels, { formatter: function (val, c) {
        var p = pt(c.w, c.seriesIndex, c.dataPointIndex);
        return p.text !== undefined ? p.text : val;
      } });
    }
    if (n.label_colors) {
      o.dataLabels = Object.assign({}, o.dataLabels, { style: Object.assign({}, (o.dataLabels || {}).style, {
        colors: [function (c) { return pt(c.w, c.seriesIndex, c.dataPointIndex).label_color || "#191919"; }] }) });
    }
    Object.keys(n.axes || {}).forEach(function (ax) {
      var key = ax + "axis", unit = n.axes[ax], axis = o[key] || {};
      var one = function (a) {
        return Object.assign({}, a, { labels: Object.assign({}, a.labels || {}, {
          formatter: function (v) { return typeof v === "number" ? fmtNum(v) + unit : v; } }) });
      };
      o[key] = Array.isArray(axis) ? axis.map(one) : one(axis);
    });
    o.chart = Object.assign({}, o.chart, { animations: { enabled: false }, toolbar: { show: false },
                                           events: {}, height: panel.height });
    o.tooltip = { enabled: false };
    return o;
  }

  function failed(el, err) {
    window.reportErrors += 1;
    el.innerHTML = "";
    el.className += " chart-error";
    el.textContent = "This chart could not be drawn.";
    if (window.console) console.error(err);
  }

  function drawApex(el, panel) {
    try {
      var chart = new ApexCharts(el, apexOptions(panel));
      return Promise.resolve(chart.render()).catch(function (err) { failed(el, err); });
    } catch (err) {
      failed(el, err);
      return Promise.resolve();
    }
  }

  function drawLeaflet(el, panel) {
    try {
      var m = panel.map, geo = data.maps[m.name];
      if (!geo) throw new Error("No outlines for " + m.name);
      var by = {};
      m.areas.forEach(function (a) { by[a.name] = a; });
      var colour = function (f) { return (by[f.properties.name] || {}).color || m.empty_color; };
      var map = L.map(el, { zoomControl: false, attributionControl: true, zoomSnap: 0.1,
                            dragging: false, scrollWheelZoom: false, fadeAnimation: false,
                            zoomAnimation: false, markerZoomAnimation: false });
      map.attributionControl.setPrefix(false).addAttribution(data.map_attribution || "Boundaries: Census 2011 (DataMeet)");
      var layer = L.geoJSON(geo, { style: function (f) {
        return { fillColor: colour(f), fillOpacity: 1,
                 color: m.borders === "areas" ? "#ffffff" : colour(f),
                 weight: m.borders === "areas" ? 0.8 : 1.2 };
      } }).addTo(map);
      map.fitBounds(layer.getBounds(), { animate: false });
      var legend = L.control({ position: "bottomleft" });
      legend.onAdd = function () {
        var d = L.DomUtil.create("div", "nimbli-legend");
        m.legend.forEach(function (s) {
          var row = document.createElement("div"), sw = document.createElement("i");
          sw.style.background = s.color;
          row.appendChild(sw);
          row.appendChild(document.createTextNode(s.label));
          d.appendChild(row);
        });
        return d;
      };
      legend.addTo(map);
    } catch (err) {
      failed(el, err);
    }
    return Promise.resolve();
  }

  function draw(c) {
    var el = document.querySelector('[data-chart="' + c.id + '"]');
    if (!el) return Promise.resolve();
    if (c.panel.renderer === "leaflet") return drawLeaflet(el, c.panel);
    if (c.panel.renderer === "apexcharts") return drawApex(el, c.panel);
    return Promise.resolve();
  }

  var fonts = document.fonts && document.fonts.ready ? document.fonts.ready : Promise.resolve();
  fonts.then(function () { return Promise.all(data.charts.map(draw)); })
    .catch(function (err) { if (window.console) console.error(err); })
    .then(function () {
      // two frames, so the last SVG paths are laid out before printing
      requestAnimationFrame(function () { requestAnimationFrame(function () { window.reportReady = true; }); });
    });
})();
