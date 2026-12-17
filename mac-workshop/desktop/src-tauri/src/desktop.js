// Adapt the installed Workshop only inside its main macOS window.
(() => {
  if (location.protocol !== 'http:' || location.hostname !== '127.0.0.1' || location.pathname !== '/') return;
  const byId = id => document.getElementById(id);
  const native = action => location.assign('/__desktop/' + action);
  let timer;
  window.workshopNotice = text => {
    const toast = byId('workshopToast');
    if (!toast) return;
    toast.textContent = text;
    toast.hidden = false;
    clearTimeout(timer);
    timer = setTimeout(() => {toast.hidden = true}, 5000);
  };
  const controls = {
    generator: 'openMetal', import: 'openImport', export: 'exportModel', collection: 'openLibrary',
    topology: 'prepareReQuad', animate: 'rigTab', fit: 'fit', wireframe: 'wireframe'
  };
  window.workshopAction = action => {
    const button = byId(controls[action]);
    if (document.querySelector('dialog[open]')) return window.workshopNotice('Close the current dialog first.');
    if (!button || button.hidden || button.disabled) {
      return window.workshopNotice(action === 'topology' ?
        'Select an unrigged model to use ReQuad.' : 'Select a completed model first.');
    }
    button.click();
  };
  document.addEventListener('click', event => {
    // All shutdown requests must pass through the native idle check.
    if (event.target.closest('#shutdown')) {
      event.preventDefault();
      event.stopImmediatePropagation();
      native('quit-workshop');
    }
    const a = event.target.closest('a[href]');
    if (a && a.pathname.startsWith('/api/') && /^download(Blender|Glb|Stl|Height|Unity)$/.test(a.id)) {
      a.download = '';
    }
  }, true);

  addEventListener('DOMContentLoaded', () => {
    if (!byId('creationPanel')) return;
    document.title = 'TRELLIS Workshop';
    document.querySelector('.brand strong em').textContent = 'Workshop';
    document.querySelector('[data-workflow-tab="imageTab"]').lastChild.textContent = 'Models';
    document.querySelector('#imageTab .nav-text').textContent = 'Models';
    byId('openStudioGuide').title = 'Open the Workshop guide';
    document.querySelector('#empty h3').textContent = 'Create or open a model';
    document.querySelector('#empty p').textContent = 'Drop a reference image here, press ⌘N to generate, or choose a model from your collection.';
    const sheet = document.createElement('link');
    sheet.rel = 'stylesheet';
    sheet.href = '/web/metal-generator.css?v=1';
    document.head.append(sheet);
    const style = document.createElement('style');
    style.textContent = `
      body {font-family:-apple-system,BlinkMacSystemFont,sans-serif}
      #shutdown, #form, #creationPanel:has(#form[hidden]) #desktopTools,
      #creationPanel:has(#form:not([hidden])) > .panel-heading {display:none!important}
      #desktopTools {display:grid;grid-template-columns: minmax(0, 1fr);gap:8px;padding:2px 0 16px}
      #desktopTools h2 {font-size:19px;letter-spacing:-.4px;margin:0 0 9px}
      #desktopTools h3 {font-size:10px;letter-spacing:1.35px;text-transform:uppercase;
        color:var(--muted);font-weight:620;margin:15px 0 2px}
      #desktopTools button {justify-content:start;padding:12px 10px;min-height:40px;
        gap:10px;text-align:left;border-radius:8px;font-size:12px;font-weight:580}
      #desktopTools button.secondary {border:1px solid var(--line);background:#19221f}
      #desktopTools button.secondary:hover:enabled {border-color:#618445;background:#22301f}
      #desktopTools button svg {width:17px;height:17px}
      #desktopTools kbd {margin-left:auto;opacity:.72;font:12px -apple-system,sans-serif}
      #desktopTools .hint {color:#b2bfb2;line-height:1.5;margin:1px 0 0;font-size:11.5px}
      #desktopTools .hint[data-ready=false] {color:#efc589}
      #desktopTools .hint[data-ready=true]::before {content:'●';color:var(--accent);margin-right:6px}
      #workshopToast {position:fixed;left:50%;bottom:32px;transform:translateX(-50%);
        font-size:13px;border:1px solid #536648;border-radius:10px;padding:13px 20px;
        color:var(--text);background:#18231c;box-shadow:0 6px 24px #0007;z-index:9999;overflow-wrap:anywhere}
      @media(max-width:1340px){.top-status #runtime {display:none}}
      @media(max-width:1140px){.brand .version,#studioCurrentVersion {display:none!important}}
    `;
    document.head.append(style);
    const toast = document.createElement('div');
    toast.id = 'workshopToast';
    toast.setAttribute('role','status');
    toast.hidden = true;
    document.body.append(toast);
    // Keep the upstream form mounted so animation and terrain modes can manage state.
    const tools = document.createElement('section');
    tools.id = 'desktopTools';
    byId('form').before(tools);
    const add = (tag, label) => {
      const node = document.createElement(tag);
      node.textContent = label;
      tools.append(node);
      return node;
    };
    function tool(name, icon, key, shortcut, kind='secondary') {
      const b = add('button', '');
      b.className = kind;
      b.dataset.tool = key;
      b.innerHTML = '<svg class="ui-icon" aria-hidden="true"><use href="/web/icons.svg#' + icon + '"/></svg>';
      b.append(name);
      if (shortcut) {
        const k = document.createElement('kbd');
        k.textContent = shortcut;
        b.append(k);
      }
      b.onclick = () => controls[key] ? window.workshopAction(key) : native(key);
      return b;
    }
    add('h2','Model workshop');
    const create = tool('Image to 3D','sparkles','generator','⌘N','primary');
    create.id = 'openMetal';
    // The local UI module enables this once its inputs are wired.
    create.disabled = true;
    create.onclick = () => window.dispatchEvent(new Event('workshop:generate'));
    tool('Import model','import','import','⌘O');
    const metal = add('div','');
    metal.id = 'metalStatus';
    add('h3','Selected model');
    const quad = tool('ReQuad','layers','topology','⌘2');
    quad.title = 'Improve topology on an unrigged copy';
    tool('Rig & animate','skeleton','animate','⌘3');
    const save = tool('Export model','download','export','⇧⌘E');
    const hint = add('p','');
    hint.className = 'hint';
    add('h3','Files');
    tool('Collection','grid','collection','⌘1');
    tool('Downloads','folder','show-downloads','⇧⌘D');
    const ready = add('p','Checking UniRig…');
    ready.className = 'hint';
    const sync = () => {
      const re = byId('prepareReQuad');
      quad.disabled = !re || re.hidden || re.disabled;
      save.disabled = byId('exportModel').disabled;
      hint.textContent = save.disabled ? 'Select a model from your collection.' :
        quad.disabled ? 'Select an unrigged model to use ReQuad.' : 'ReQuad creates a separate copy before rigging.';
    };
    const observer = new MutationObserver(sync);
    observer.observe(byId('exportModel'),{attributes:true,attributeFilter:['disabled']});
    const watchQuad = () => {
      const quadControl = byId('prepareReQuad');
      if (!quadControl) return setTimeout(watchQuad, 500);
      observer.observe(quadControl,{attributes:true,attributeFilter:['disabled','hidden']});
      sync();
    };
    sync();
    watchQuad();
    const check = async () => {
      try {
        const result = await (await fetch('/api/components',{cache:'no-store'})).json();
        ready.dataset.ready = String(!!result.unirig?.ready);
        ready.textContent = result.unirig?.message || 'Check UniRig in Components.';
      } catch {
        ready.dataset.ready = 'false';
        ready.textContent = 'Could not reach the local service.';
      }
    };
    check();
    addEventListener('focus', check);
  }, {once:true});
})();
