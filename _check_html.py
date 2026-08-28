with open(r'D:\projects\fission-studio\static\index.html', 'r', encoding='utf-8') as f:
    content = f.read()

# Check for key markers
markers = [
    'pmFreeGenerate',
    'free-generate',
    'function pmLoadRuns',
    'function pmRenderRunDetail',
    'function pmExecuteStep',
    'pm-template-card',
    'min-height:360px',
]
for m in markers:
    count = content.count(m)
    pos = content.find(m)
    line = content[:pos].count('\n') + 1 if pos >= 0 else -1
    print(f'{m}: count={count}, first_line={line}')

# Show pmLoadRuns current content
pos = content.find('async function pmLoadRuns()')
if pos >= 0:
    end = content.find('\n}', pos + 100)
    # find the actual end - look for the closing of the function
    chunk = content[pos:pos+2000]
    print('\n=== pmLoadRuns current ===')
    print(repr(chunk[:1500]))
