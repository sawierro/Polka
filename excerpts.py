import re

# Newlines inside PDF paragraphs are often line wraps, not sentence breaks.
STOP=re.compile(r'(?<=[.!?…])(?:[»”"])?\s+|\n\s*\n+')


def join(left,right,same_page):
    if not same_page:
        return left+'\n'+right
    for size in range(min(len(left),len(right),150),0,-1):
        if left.endswith(right[:size]):
            return left+right[size:]
    return left+' '+right


def complete(con,item):
    """Expand only the displayed evidence; retrieval vectors keep their original keys."""
    center=item['body']
    first=last=item['page']
    for before in (True,False):
        op,order=('<','DESC') if before else ('>','ASC')
        rows=con.execute(f'SELECT body,page,loc FROM chunks WHERE book=? AND id{op}? ORDER BY id {order} LIMIT 4',
                         (item['book'],item['id']))
        for row in rows:
            page=first if before else last
            if page and row['page']!=page and row['page']!=page+(-1 if before else 1):
                break
            if not page and row['loc']!=item['loc']:
                break
            if before and re.match(r'^\s*(?:[А-ЯЁA-Z]|\d+[.)]\s|[•—])',center):
                break
            if not before and re.search(r'[.!?…][»”"]?$',center):
                break
            if before:
                combined=join(row['body'],center,row['page']==page)
                prefix=combined[:-len(center)]
                breaks=list(STOP.finditer(prefix))
                start=breaks[-1].end() if breaks else 0
                extra=prefix[start:]
                if not extra.strip():
                    break
                first=row['page']
                center=extra+center
                if breaks:
                    break
            else:
                combined=join(center,row['body'],row['page']==page)
                match=STOP.search(combined,len(center))
                last=row['page']
                center=combined[:match.end()].rstrip() if match else combined
                if match:
                    break
    item['body']=center
    if first!=last:
        item['loc']=f'Стр. {first}–{last}'
    return item
