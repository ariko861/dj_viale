// Images dans l'éditeur des nouveautés : envoi au serveur des images glissées, collées
// ou choisies avec le bouton « Insérer une image ». Concerne les éditeurs qui portent
// data-upload-url (cf. NouveauteAdmin.formfield_for_dbfield).
(() => {
  const csrf = () => document.querySelector('[name=csrfmiddlewaretoken]')?.value;

  document.addEventListener('trix-file-accept', (event) => {
    if (event.target.dataset.uploadUrl && !event.file.type.startsWith('image/')) {
      event.preventDefault();
      alert('Seules les images peuvent être insérées.');
    }
  });

  document.addEventListener('trix-attachment-add', async (event) => {
    const url = event.target.dataset.uploadUrl;
    const attachment = event.attachment;
    if (!url || !attachment.file) return;
    const data = new FormData();
    data.append('image', attachment.file);
    try {
      const resp = await fetch(url, {method: 'POST', body: data, headers: {'X-CSRFToken': csrf()}});
      const json = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(json.erreur || `erreur ${resp.status}`);
      attachment.setAttributes({url: json.url});
    } catch (error) {
      attachment.remove();
      alert(`L'image n'a pas été envoyée : ${error.message}`);
    }
  });

  // Ajouté au chargement de la page, sans attendre l'initialisation de Trix : l'éditeur
  // n'est sollicité qu'au clic.
  const ajouterBouton = (editor) => {
    const input = Object.assign(document.createElement('input'), {type: 'file', accept: 'image/*', multiple: true, hidden: true});
    const bouton = Object.assign(document.createElement('button'), {type: 'button', textContent: 'Insérer une image'});
    bouton.className = 'mt-2 border border-base-200 px-3 py-1 rounded-default cursor-pointer dark:border-base-700';
    bouton.addEventListener('click', () => input.click());
    input.addEventListener('change', () => {
      for (const file of input.files) editor.editor.insertFile(file);
      input.value = '';
    });
    editor.after(bouton, input);
  };

  document.addEventListener('DOMContentLoaded', () => {
    document.querySelectorAll('trix-editor[data-upload-url]').forEach(ajouterBouton);
  });
})();
