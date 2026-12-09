function readAtlassian({key, heading}) {
    const root = document.querySelector('main,[role=main]') || document.body;
    const visible = el => el && el.getClientRects().length && getComputedStyle(el).visibility === 'visible'
        && el.checkVisibility?.({opacityProperty: true, visibilityProperty: true}) !== false
        && !el.closest('[hidden],[aria-hidden=true],input,textarea,[contenteditable=true],script,style,template');
    const text = el => visible(el) ? (el.innerText || '').trim().replace(/\s+/g, ' ') : '';
    const first = (selector, within=root) => [...within.querySelectorAll(selector)].find(el => text(el));
    const title = text(first('#summary-val,[data-testid$="summary.heading"]') ||
        first('h1,[role=heading][aria-level="1"]')).slice(0, 300);
    const alert = text(first('[role=alert]', document)).slice(0, 400);
    const result = {title, alert, detail: '', busy: Boolean(root.closest('[aria-busy=true]'))};
    if (title || alert) {
        result.detail = text(first('p')).slice(0, 400);
    }
    if (key) {
        const keyNode = [...root.querySelectorAll('#key-val,a,span,[data-testid*="breadcrumbs"]')]
            .find(el => text(el).toUpperCase() === key);
        let status = first('#status-val,[data-testid$="status-field-wrapper"],[data-testid$="status-field"]');
        if (!status) {
            const label = [...root.querySelectorAll('dt,label,th,span')].find(el => /^status:?$/i.test(text(el)));
            status = label?.control || label?.nextElementSibling;
        }
        const value = text(status).replace(/^Status\s*:\s*/i, '').trim().slice(0, 160);
        if (keyNode && title) {
            const issue = result.jira_issue = {key: text(keyNode), title};
            if (value) issue.status = value;
            const label = [...root.querySelectorAll('h2,h3,h4,[role=heading],dt,label')]
                .find(el => /^description:?$/i.test(text(el)));
            const field = [...root.querySelectorAll('#description-val,[data-testid$="description-content"],' +
                '[data-testid$="rich-text.description"],[data-testid$="description-field"]')]
                .find(visible) || label?.control || label?.nextElementSibling;
            const description = text(field).replace(/^Description(?:\s*:\s*|\s+)/i, '').trim();
            if (description && !field.closest('[aria-busy=true]')) {
                if (/^(?:no description(?: (?:has been )?(?:provided|added))?|add (?:a )?description|click to (?:add|edit)(?: a| the)? description)[.!]?$/i.test(description)) {
                    issue.description_state = "empty";
                } else {
                    issue.description_state = "present";
                    issue.description = description.slice(0, 1600);
                    if (description.length > 1600) issue.description_truncated = true;
                }
            }
        }
    }
    if (heading) {
        const content = first('article,#main-content,[data-testid="page-content"]') || root;
        const headings = [...content.querySelectorAll('h1,h2,h3,h4,h5,h6,[role=heading]')].filter(visible);
        const level = el => Number(el.getAttribute('aria-level') || el.tagName.slice(1)) || 6;
        const parents = [], paths = new Map();
        for (const el of headings) {
            while (parents.length && level(parents.at(-1)) >= level(el)) parents.pop();
            parents.push(el);
            paths.set(el, parents.map(text).join(' > '));
        }
        const query = heading.toLowerCase().trim();
        const matches = headings.filter(el => text(el).toLowerCase() === query ||
            (' > ' + paths.get(el).toLowerCase()).endsWith(' > ' + query));
        result.section_matches = matches.length;
        if (matches.length !== 1) result.heading_choices = (matches.length ? matches : headings)
            .slice(0, 8).map(el => paths.get(el).slice(0, 240));
        if (matches.length === 1) {
            const start = matches[0];
            const end = headings.slice(headings.indexOf(start) + 1).find(el => level(el) <= level(start));
            const walker = document.createTreeWalker(content, NodeFilter.SHOW_TEXT);
            walker.currentNode = start;
            let node, lastBlock, passage = '';
            while (passage.length < 1200 && (node = walker.nextNode())) {
                if (end && !(node.compareDocumentPosition(end) & Node.DOCUMENT_POSITION_FOLLOWING)) break;
                if (start.contains(node) || !visible(node.parentElement) ||
                    node.parentElement.closest('nav,aside,footer,[role=navigation]')) continue;
                const block = node.parentElement.closest('p,li,td,th,blockquote,pre,h1,h2,h3,h4,h5,h6,div');
                if (lastBlock !== block) passage += ' ';
                passage += node.textContent.replace(/\s+/g, ' ');
                lastBlock = block;
            }
            passage = passage.replace(/\s+/g, ' ').trim();
            if (title && passage) {
                result.section = {title, heading: text(start), passage: passage.slice(0, 1200)};
                if (query.includes(' > ')) result.section.path = paths.get(start);
            }
        }
    }
    return result;
}
