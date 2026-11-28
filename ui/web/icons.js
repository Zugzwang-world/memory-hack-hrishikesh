// Twine icons: hand-written inline SVG on a 24px grid, 2px stroke, round caps and joins.
// No brand logos: each app glyph is a generic shape. They inherit the text colour (currentColor).
// All of this is fixed markup written here; nothing from the assistant ever goes through it.
(function () {
  var PATHS = {
    // the logo: a knot drawn from a trefoil curve (three strands, a gap at each under-pass)
    knot: '<path d="M9.7 16.3C7.9 13.7 7.2 10.3 7.8 7.7C8.3 5.1 10.2 3.4 12.1 3.5C14 3.6 15.8 5.4 16.3 8"/>' +
          '<path d="M15.5 14.2C14.2 17.1 11.6 19.4 9 20.2C6.5 21 4.1 20.2 3.2 18.5C2.3 16.8 3 14.4 5 12.6"/>' +
          '<path d="M10.8 10.3C13.9 10 17.3 11 19.2 12.8C21.2 14.6 21.7 17.1 20.7 18.7C19.7 20.3 17.2 21 14.7 20.1"/>',

    // the three things you can do
    tell:  '<path d="M4 20l4-1 11-11a2.8 2.8 0 0 0-4-4L4 15l-1 4z"/><path d="M13.5 6.5l4 4"/>',
    ask:   '<circle cx="12" cy="12" r="9"/><path d="M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.7.4-1 .9-1 1.7"/><path d="M12 17h.01"/>',
    do:    '<path d="M13 3L5 14h6l-1 7 8-11h-6z"/>',
    send:  '<path d="M12 19V5"/><path d="M5 12l7-7 7 7"/>',

    // the seven apps of the mock workspace
    slack:     '<path d="M9 4L7 20M17 4l-2 16M4 9h17M3 15h17"/>',
    calendar:  '<rect x="3" y="5" width="18" height="16" rx="3"/><path d="M3 10h18M8 3v4M16 3v4"/>',
    email:     '<rect x="3" y="5" width="18" height="14" rx="3"/><path d="M3.5 7.5l8.5 6 8.5-6"/>',
    docs:      '<path d="M7 3h7l5 5v11a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z"/><path d="M14 3v5h5M8 13h8M8 17h6"/>',
    tasks:     '<rect x="4" y="4" width="16" height="16" rx="3"/><path d="M8 12l3 3 5-6"/>',
    reminders: '<path d="M6 9a6 6 0 0 1 12 0c0 6 2 7 2 7H4s2-1 2-7z"/><path d="M10 20a2 2 0 0 0 4 0"/>',
    contacts:  '<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4 3.6-7 8-7s8 3 8 7"/>',

    // small helpers
    check:    '<path d="M5 12.5l4.5 4.5L19 7"/>',
    clock:    '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    chevron:  '<path d="M9 6l6 6-6 6"/>',
    reset:    '<path d="M20 12a8 8 0 1 1-2.4-5.7"/><path d="M20 4v4.5h-4.5"/>',
    replay:   '<path d="M8 5l11 7-11 7z"/>',
    warning:  '<path d="M12 3.5l9.5 16.5h-19z"/><path d="M12 10v4M12 17h.01"/>',
    close:    '<path d="M6 6l12 12M18 6L6 18"/>',
    dots:     '<circle cx="5" cy="12" r="1.2"/><circle cx="12" cy="12" r="1.2"/><circle cx="19" cy="12" r="1.2"/>',
    chat:     '<path d="M5 4h14a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-7l-5 4v-4H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z"/>',
    apps:     '<rect x="4" y="4" width="7" height="7" rx="2"/><rect x="13" y="4" width="7" height="7" rx="2"/>' +
              '<rect x="4" y="13" width="7" height="7" rx="2"/><rect x="13" y="13" width="7" height="7" rx="2"/>',
    plug:     '<path d="M9 3v5M15 3v5M6 8h12v3a6 6 0 0 1-12 0z"/><path d="M12 17v4"/>',
    layers:   '<path d="M12 3l9 5-9 5-9-5z"/><path d="M3 13l9 5 9-5"/><path d="M3 17.5l9 5 9-5"/>',
    repeat:   '<path d="M17 2l4 4-4 4"/><path d="M3 11V9a3 3 0 0 1 3-3h15"/><path d="M7 22l-4-4 4-4"/><path d="M21 13v2a3 3 0 0 1-3 3H3"/>'
  };

  // icon('knot') -> the <svg> markup. Unknown names fall back to a plain dot.
  window.icon = function (name) {
    var inner = PATHS[name] || '<circle cx="12" cy="12" r="2"/>';
    return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" ' +
           'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">' + inner + '</svg>';
  };
})();
