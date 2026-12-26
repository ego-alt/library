/** Prefix for API and navigation paths when mounted under a subpath (e.g. /library). */
window.APP_ROOT = window.APP_ROOT || "";

function appUrl(path) {
    const root = window.APP_ROOT || "";
    return root + (path.startsWith("/") ? path : `/${path}`);
}

// The version in this script's own address (?v=), which the icons share.
const ASSET_VERSION = new URL(document.currentScript.src).search;

/** An icon from the app's one set (static/icons.svg, Lucide), as markup:
 * icon('x'). Its size follows the text (1.15em); its colour, currentColor. */
function icon(name) {
    return `<svg class="icon" aria-hidden="true"><use href="${appUrl('/static/icons.svg')}${ASSET_VERSION}#${name}"></use></svg>`;
}

/** The same, as an element, for code that builds elements. */
function iconEl(name) {
    const t = document.createElement('template');
    t.innerHTML = icon(name);
    return t.content.firstElementChild;
}
