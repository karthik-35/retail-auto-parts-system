"""Submit server-rendered forms via Flask, without bypassing their hidden fields.

This exercises HTML/HTTP wiring, not JavaScript, browser layout, or native dialogs.
"""
from html.parser import HTMLParser
from werkzeug.datastructures import MultiDict


class FormPage(HTMLParser):
    def __init__(self, response):
        super().__init__(convert_charrefs=True)
        self.path = response.request.path
        self.forms, self.controls, self.links = [], [], []
        self.current = self.field = self.option = None
        self.feed(response.get_data(as_text=True))
        by_id = {form.get('id'): index for index, form in enumerate(self.forms) if form.get('id')}
        for owner, name, value in self.controls:
            index = by_id.get(owner) if isinstance(owner, str) else owner
            if index is not None:
                self.forms[index]['data'].add(name, value)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'a' and attrs.get('href'):
            self.links.append(attrs['href'])
        if tag == 'form':
            self.current = len(self.forms)
            self.forms.append({**attrs, 'data': MultiDict(), 'action': attrs.get('action') or self.path})
        owner = attrs.get('form', self.current)
        if tag == 'input' and attrs.get('name') and 'disabled' not in attrs:
            kind = attrs.get('type', 'text')
            if kind not in {'button', 'submit', 'reset', 'file'} and (kind not in {'checkbox', 'radio'} or 'checked' in attrs):
                self.controls.append((owner, attrs['name'], attrs.get('value', 'on' if kind in {'checkbox', 'radio'} else '')))
        elif tag in {'textarea', 'select'}:
            self.field = {**attrs, 'tag': tag, 'owner': owner, 'text': '', 'options': []}
        elif tag == 'option' and self.field:
            self.option = {**attrs, 'text': ''}

    def handle_data(self, data):
        if self.option is not None:
            self.option['text'] += data
        elif self.field and self.field['tag'] == 'textarea':
            self.field['text'] += data

    def handle_endtag(self, tag):
        if tag == 'form':
            self.current = None
        elif tag == 'option' and self.option is not None:
            self.field['options'].append(self.option)
            self.option = None
        elif tag in {'textarea', 'select'} and self.field:
            field = self.field
            if field.get('name') and 'disabled' not in field:
                values = [field['text']]
                if tag == 'select':
                    options = [option for option in field['options'] if 'disabled' not in option]
                    chosen = [option for option in options if 'selected' in option] or options[:1]
                    values = [option.get('value', option['text']) for option in chosen]
                self.controls.extend((field['owner'], field['name'], value) for value in values)
            self.field = None

    def form(self, action=None, form_id=None, method=None, **values):
        matches = [form for form in self.forms
                   if (action is None or form['action'] == action)
                   and (form_id is None or form.get('id') == form_id)
                   and (method is None or form.get('method', 'get').lower() == method)
                   and all(form['data'].get(key) == str(value) for key, value in values.items())]
        if len(matches) != 1:
            raise AssertionError(f'Expected one matching form on {self.path}, found {len(matches)}')
        return matches[0]


def submit(client, form, **updates):
    data = form['data'].copy()
    for name, value in updates.items():
        data.setlist(name, value if isinstance(value, list) else [str(value)])
    if form.get('method', 'get').lower() == 'get':
        return client.get(form['action'], query_string=data, follow_redirects=True)
    return client.post(form['action'], data=data, follow_redirects=True)
