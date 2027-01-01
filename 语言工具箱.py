import ast
import base64
import dis
import getpass
import gzip
import hashlib
import io
import keyword
import marshal
import os
import re
import shutil
import subprocess
import sys
import time
import zlib
from bisect import bisect_right


def _keyword_set(text):
    return frozenset(text.split())


PY_KEYWORDS = frozenset(keyword.kwlist)
C_KEYWORDS = _keyword_set('''
auto break case char const continue default do double else enum extern float for goto if inline int long
register restrict return short signed sizeof static struct switch typedef union unsigned void volatile while
_Alignas _Alignof _Atomic _Bool _Complex _Generic _Imaginary _Noreturn _Static_assert _Thread_local
''')
CPP_KEYWORDS = C_KEYWORDS | _keyword_set('''
alignas alignof and and_eq asm bool catch class compl concept consteval constexpr constinit const_cast
co_await co_return co_yield decltype delete dynamic_cast explicit export false friend mutable namespace new
noexcept not not_eq nullptr operator or or_eq private protected public reinterpret_cast requires static_assert
static_cast template this thread_local throw true try typeid typename using virtual wchar_t xor xor_eq
''')
SHELL_KEYWORDS = _keyword_set('''
if then else elif fi for while until do done case esac function select time coproc in
''')
LUA_KEYWORDS = _keyword_set('''
and break do else elseif end false for function goto if in local nil not or repeat return then true until while
''')
JS_KEYWORDS = _keyword_set('''
await break case catch class const continue debugger default delete do else enum export extends false finally
for function if implements import in instanceof interface let new null package private protected public return
static super switch this throw true try typeof var void while with yield
''')
JAVA_KEYWORDS = _keyword_set('''
abstract assert boolean break byte case catch char class const continue default do double else enum extends
final finally float for goto if implements import instanceof int interface long native new package private
protected public return short static strictfp super switch synchronized this throw throws transient true try
void volatile while
''')
CSHARP_KEYWORDS = _keyword_set('''
abstract as base bool break byte case catch char checked class const continue decimal default delegate do
double else enum event explicit extern false finally fixed float for foreach goto if implicit in int interface
internal is lock long namespace new null object operator out override params private protected public readonly
ref return sbyte sealed short sizeof stackalloc static string struct switch this throw true try typeof uint
ulong unchecked unsafe ushort using virtual void volatile while
''')
GO_KEYWORDS = _keyword_set('''
break default func interface select case defer go map struct chan else goto package switch const fallthrough
if range type continue for import return var
''')
R_KEYWORDS = _keyword_set('''
if else repeat while function for next break in TRUE FALSE NULL Inf NaN NA NA_integer_ NA_real_
NA_complex_ NA_character_
''')
SQL_KEYWORDS = _keyword_set('''
SELECT FROM WHERE AND OR NOT NULL INSERT UPDATE DELETE CREATE TABLE DROP ALTER JOIN LEFT RIGHT INNER OUTER ON
GROUP BY ORDER HAVING UNION ALL DISTINCT AS SET VALUES INTO LIMIT OFFSET CASE WHEN THEN ELSE END PRIMARY KEY
FOREIGN REFERENCES DEFAULT CHECK UNIQUE INDEX VIEW TRIGGER PROCEDURE FUNCTION BEGIN COMMIT ROLLBACK
TRANSACTION WITH RECURSIVE EXISTS IN IS LIKE BETWEEN ASC DESC GRANT REVOKE
''')


def _language(key, label, line=(), block=(), quotes=('"', "'"), keywords=(), checker=None,
              ident=r'[A-Za-z_][A-Za-z0-9_]*', boundary=r'A-Za-z0-9_', **options):
    profile = {
        'key': key,
        'label': label,
        'line_comments': tuple(line),
        'block_comments': tuple(block),
        'quotes': tuple(quotes),
        'keywords': frozenset(keywords),
        'checker': checker,
        'ident_pattern': ident,
        'boundary_chars': boundary,
        'triple_quotes': False,
        'triple_no_escape': False,
        'backtick': False,
        'backtick_no_escape': False,
        'multiline_strings': False,
        'single_no_escape': False,
        'hash_boundary': False,
        'lua_long': False,
        'cpp_raw': False,
        'digit_separator': False,
        'sql_quote_escape': False,
        'keyword_ci': False,
    }
    profile.update(options)
    return profile


LANGUAGES = {
    'python': _language('python', 'Python', line=('#',), keywords=PY_KEYWORDS, checker='python',
                        triple_quotes=True),
    'c': _language('c', 'C', line=('//',), block=(('/*', '*/'),), keywords=C_KEYWORDS, checker='c',
                   digit_separator=True),
    'cpp': _language('cpp', 'C++', line=('//',), block=(('/*', '*/'),), keywords=CPP_KEYWORDS,
                     checker='cpp', digit_separator=True, cpp_raw=True),
    'sh': _language('sh', 'Shell', line=('#',), keywords=SHELL_KEYWORDS, checker='sh',
                    single_no_escape=True, multiline_strings=True, hash_boundary=True),
    'lua': _language('lua', 'Lua', line=('--',), keywords=LUA_KEYWORDS, checker='lua', lua_long=True),
    'javascript': _language('javascript', 'JavaScript', line=('//',), block=(('/*', '*/'),),
                            keywords=JS_KEYWORDS, checker='node', backtick=True,
                            ident=r'[A-Za-z_$][A-Za-z0-9_$]*', boundary=r'A-Za-z0-9_$'),
    'typescript': _language('typescript', 'TypeScript', line=('//',), block=(('/*', '*/'),),
                            keywords=JS_KEYWORDS | _keyword_set('abstract declare interface'),
                            backtick=True, ident=r'[A-Za-z_$][A-Za-z0-9_$]*', boundary=r'A-Za-z0-9_$'),
    'java': _language('java', 'Java', line=('//',), block=(('/*', '*/'),), keywords=JAVA_KEYWORDS,
                      triple_quotes=True),
    'csharp': _language('csharp', 'C#', line=('//',), block=(('/*', '*/'),), keywords=CSHARP_KEYWORDS,
                        triple_quotes=True, triple_no_escape=True),
    'go': _language('go', 'Go', line=('//',), block=(('/*', '*/'),), keywords=GO_KEYWORDS,
                    backtick=True, backtick_no_escape=True),
    'r': _language('r', 'R', line=('#',), keywords=R_KEYWORDS),
    'sql': _language('sql', 'SQL', line=('--',), block=(('/*', '*/'),), keywords=SQL_KEYWORDS,
                     multiline_strings=True, sql_quote_escape=True, keyword_ci=True),
    'css': _language('css', 'CSS', block=(('/*', '*/'),)),
}

LANGUAGE_BY_EXTENSION = {
    '.py': 'python', '.pyw': 'python',
    '.c': 'c', '.h': 'c',
    '.cc': 'cpp', '.cpp': 'cpp', '.cxx': 'cpp', '.c++': 'cpp',
    '.hpp': 'cpp', '.hh': 'cpp', '.hxx': 'cpp', '.h++': 'cpp', '.ino': 'cpp',
    '.sh': 'sh', '.bash': 'sh', '.zsh': 'sh', '.ksh': 'sh',
    '.lua': 'lua',
    '.js': 'javascript', '.mjs': 'javascript', '.cjs': 'javascript', '.jsx': 'javascript',
    '.ts': 'typescript', '.tsx': 'typescript', '.mts': 'typescript', '.cts': 'typescript',
    '.java': 'java', '.cs': 'csharp', '.go': 'go', '.r': 'r', '.sql': 'sql', '.css': 'css',
}
SHELL_RC_NAMES = {'.bashrc', '.bash_profile', '.profile', '.zshrc', '.zprofile', '.kshrc'}


def detect_language(file_path, text):
    extension = os.path.splitext(file_path)[1].lower()
    basename = os.path.basename(file_path).lower()
    if extension in LANGUAGE_BY_EXTENSION:
        return LANGUAGE_BY_EXTENSION[extension]
    if basename in SHELL_RC_NAMES:
        return 'sh'
    first_line = text.split('\n', 1)[0].lower()
    if first_line.startswith('#!'):
        if 'python' in first_line:
            return 'python'
        if 'lua' in first_line:
            return 'lua'
        if 'node' in first_line:
            return 'javascript'
        if re.search(r'\b(bash|zsh|ksh|dash|sh)\b', first_line):
            return 'sh'
    print('未识别文件类型，按 Python 规则处理。')
    return 'python'

path = sys.argv[1] if len(sys.argv) > 1 else input('请输入文件路径：').strip().strip('"')
table = path + '.改名表.txt'

with open(path, encoding='utf-8-sig') as f:
    code = f.read()
    newline = f.newlines[0] if isinstance(f.newlines, tuple) else f.newlines  # 保留原换行符
PROFILE = LANGUAGES[detect_language(path, code)]
print(f'识别语言：{PROFILE["label"]}')


def check():
    checker = PROFILE['checker']
    if checker == 'python':
        try:
            compile(code, path, 'exec')
            print('语法检查通过（注释掉的代码不检查）')
        except SyntaxError as e:
            print(f'语法错误：第 {e.lineno} 行，{e.msg}')
        return

    extension = os.path.splitext(path)[1].lower()
    commands = []
    if checker == 'c':
        commands = [('gcc', ['-fsyntax-only', '-x', 'c', path]),
                    ('clang', ['-fsyntax-only', '-x', 'c', path]),
                    ('cc', ['-fsyntax-only', '-x', 'c', path])]
    elif checker == 'cpp':
        commands = [('g++', ['-fsyntax-only', '-x', 'c++', path]),
                    ('clang++', ['-fsyntax-only', '-x', 'c++', path]),
                    ('c++', ['-fsyntax-only', '-x', 'c++', path])]
    elif checker == 'sh':
        if extension == '.zsh':
            names = ('zsh', 'bash', 'sh')
        elif extension == '.ksh':
            names = ('ksh', 'bash', 'sh')
        else:
            names = ('bash', 'sh')
        commands = [(name, ['-n', path]) for name in names]
    elif checker == 'lua':
        commands = [('luac', ['-p', path]), ('lua', None)]
    elif checker == 'node' and extension in ('.js', '.mjs', '.cjs'):
        commands = [('node', ['--check', path])]

    if not commands:
        print(f'已保存；{PROFILE["label"]} 未启用自动语法检查。')
        return
    for program, arguments in commands:
        if not shutil.which(program):
            continue
        if program == 'lua':
            result = subprocess.run(
                [program, '-e', 'local f,e=(loadstring or load)(io.read("*a")); assert(f,e)'],
                input=code, text=True, encoding='utf-8', errors='replace',
                capture_output=True,
            )
        else:
            result = subprocess.run([program] + arguments, text=True, encoding='utf-8',
                                    errors='replace', capture_output=True)
        output = ((result.stdout or '') + (result.stderr or '')).strip()
        if result.returncode == 0:
            print('语法检查通过（注释掉的代码不检查）')
        else:
            print('语法检查失败：' + (output if output else f'{program} 返回 {result.returncode}'))
        return
    names = '、'.join(program for program, _ in commands)
    print(f'语法检查未执行：未找到 {names}（文件已保存）')


def save():
    backup = f'{path}.{time.strftime("%Y%m%d_%H%M%S")}.bak'
    n = 1
    while os.path.exists(backup):
        backup = f'{path}.{time.strftime("%Y%m%d_%H%M%S")}_{n}.bak'
        n += 1
    shutil.copy(path, backup)
    with open(path, 'w', encoding='utf-8', newline=newline) as f:
        f.write(code)
    print(f'原文件备份为 {backup}')
    check()


def _is_reserved(name):
    if PROFILE['keyword_ci']:
        return name.lower() in {word.lower() for word in PROFILE['keywords']}
    return name in PROFILE['keywords']


def _valid_new_identifier(name):
    if PROFILE['key'] == 'python':
        return name.isidentifier() and not keyword.iskeyword(name)
    return bool(re.fullmatch(PROFILE['ident_pattern'], name)) and not _is_reserved(name)


def _find_assignment_names():
    """列出代码里被赋值的变量名（含注释掉的代码），按当前语言选择匹配规则。"""
    if PROFILE['key'] == 'python':
        found = re.findall(r'^[ \t#]*([A-Za-z_]\w*)[ \t]*=(?!=)', code, flags=re.M)
        found = [name for name in found if not _is_reserved(name)]
        return list(dict.fromkeys(found))

    ident = PROFILE['ident_pattern']
    boundary = PROFILE['boundary_chars']
    pattern = re.compile(rf'(?<![{boundary}])({ident})[ \t]*=(?!=|>|~)', re.M)
    found = []
    for match in pattern.finditer(code):
        name = match.group(1)
        if _is_reserved(name):
            continue
        before = code[:match.start()].rstrip()
        if before.endswith(('.', '->', '::')):
            continue
        found.append(name)
    if PROFILE['key'] == 'lua':
        # local a, b = ... 这种一行声明多个变量时，通用的“等号前一个名字”规则会漏掉 a。
        for match in re.finditer(
                r'^[ \t]*(?:local[ \t]+)?([A-Za-z_]\w*(?:[ \t]*,[ \t]*[A-Za-z_]\w*)*)[ \t]*=(?!=)',
                code, flags=re.M):
            for name in re.findall(r'[A-Za-z_]\w*', match.group(1)):
                if not _is_reserved(name):
                    found.append(name)
    return list(dict.fromkeys(found))


def _replace_identifier_names(rules):
    global code
    boundary = 'A-Za-z0-9_' if PROFILE['key'] == 'python' else PROFILE['boundary_chars']
    names = '|'.join(re.escape(name) for name in sorted(rules, key=len, reverse=True))
    pattern = rf'(?<![{boundary}])({names})(?![{boundary}])'
    code, count = re.subn(pattern, lambda m: rules[m.group(1)], code)
    return count


def rename():
    global code
    if not os.path.exists(table):
        # 第一次运行：列出代码里被赋值的变量名（含注释掉的代码）
        names = _find_assignment_names()
        with open(table, 'w', encoding='utf-8') as f:
            f.write(''.join(f'{name}=\n' for name in names))
        check()
        print(f'已生成 {table}（当前语言：{PROFILE["label"]}）\n'
              '在等号右边填新名字，不改的留空，然后再运行一次。'
              '如果不知道，把这张表发给 AI：请修复以下变量名的拼写错误，只把新名字填在等号右边，'
              '格式为“原变量=修改后的变量”，不加引号。')
        return
    # 第二次运行：按表改名
    rules = {}
    with open(table, encoding='utf-8-sig') as f:
        for line in f:
            old, _, new = line.partition('=')
            old, new = old.strip(), new.strip()
            if old and new:
                if not _valid_new_identifier(new):
                    sys.exit(f'新名字不合法（{PROFILE["label"]}）：{new}')
                rules[old] = new
    if not rules:
        sys.exit('改名表里还没有填新名字')
    count = _replace_identifier_names(rules)
    print(f'替换了 {count} 处')
    save()


def _lua_long_level(text, pos):
    """返回 Lua 长括号的等号层数；[=[ 返回 1，[[ 返回 0，不是长括号返回 None。"""
    if pos >= len(text) or text[pos] != '[':
        return None
    j = pos + 1
    while j < len(text) and text[j] == '=':
        j += 1
    if j < len(text) and text[j] == '[':
        return j - pos - 1
    return None


def _shell_hash_starts_comment(text, pos):
    if pos == 0:
        return True
    return text[pos - 1] in ' \t\r\n;|&(`'


def _looks_like_digit_separator(text, pos):
    """C/C++14 数字分隔符：1'000、0xFF'FF、1.25'5。"""
    prefix = text[max(0, pos - 80):pos]
    if not re.search(
            r"(?:0[xX][0-9A-Fa-f']+|[0-9][0-9']*(?:\.[0-9']*)?(?:[eE][+-]?[0-9']+)?)$",
            prefix):
        return False
    return pos + 1 < len(text) and (text[pos + 1].isalnum() or text[pos + 1] == "'")


def _skip_quoted(text, pos, quote):
    """跳过字符串/字符字面量，返回结束位置。按当前语言处理三引号、反引号等写法。"""
    spec = PROFILE
    n = len(text)
    triple = spec['triple_quotes'] and text.startswith(quote * 3, pos)
    if triple:
        marker = quote * 3
        j = pos + 3
        while j < n:
            if not spec['triple_no_escape'] and text[j] == '\\':
                j += 2
                continue
            if text.startswith(marker, j):
                return j + 3
            j += 1
        return n

    j = pos + 1
    no_escape = ((quote == "'" and spec['single_no_escape']) or
                 (quote == '`' and spec['backtick_no_escape']))
    multiline = quote == '`' or spec['multiline_strings']
    while j < n:
        ch = text[j]
        if ch == '\\' and not no_escape:
            j += 2
            continue
        if spec['sql_quote_escape'] and ch == quote and j + 1 < n and text[j + 1] == quote:
            j += 2
            continue
        if ch == quote:
            return j + 1
        if ch == '\n' and not multiline:
            return j
        j += 1
    return n


def _scan_comments(text):
    """扫描行注释和块注释；跳过字符串、字符字面量和 Lua/C++ 的特殊长字面量。"""
    spec = PROFILE
    comments = []
    n = len(text)
    i = 0

    def add(start, end, kind, opener, closer):
        comments.append({'start': start, 'end': end, 'kind': kind, 'open': opener, 'close': closer})

    while i < n:
        ch = text[i]

        if spec['lua_long']:
            if text.startswith('--', i):
                j = i + 2
                level = _lua_long_level(text, j)
                if level is not None:
                    opener_end = j + 2 + level
                    closer = ']' + '=' * level + ']'
                    found = text.find(closer, opener_end)
                    end = n if found == -1 else found + len(closer)
                    add(i, end, 'block', text[i:opener_end], closer)
                    i = end
                    continue
                end = text.find('\n', i)
                end = n if end == -1 else end
                add(i, end, 'line', '--', '')
                i = end
                continue
            if ch == '[':
                level = _lua_long_level(text, i)
                if level is not None:
                    opener_end = i + 2 + level
                    closer = ']' + '=' * level + ']'
                    found = text.find(closer, opener_end)
                    i = n if found == -1 else found + len(closer)
                    continue

        if (spec['cpp_raw'] and ch in 'RuUL' and
                (i == 0 or not (text[i - 1].isalnum() or text[i - 1] == '_'))):
            raw = re.match(r'(?:u8|u|U|L)?R"([^()\\\s]{0,16})\(', text[i:])
            if raw:
                closer = ')' + raw.group(1) + '"'
                found = text.find(closer, i + raw.end())
                i = n if found == -1 else found + len(closer)
                continue

        matched = False
        for opener, closer in spec['block_comments']:
            if text.startswith(opener, i):
                found = text.find(closer, i + len(opener))
                end = n if found == -1 else found + len(closer)
                add(i, end, 'block', opener, closer)
                i = end
                matched = True
                break
        if matched:
            continue

        for opener in spec['line_comments']:
            if text.startswith(opener, i):
                if opener == '#' and spec['hash_boundary'] and not _shell_hash_starts_comment(text, i):
                    continue
                end = text.find('\n', i)
                end = n if end == -1 else end
                add(i, end, 'line', opener, '')
                i = end
                matched = True
                break
        if matched:
            continue

        if ch in spec['quotes']:
            if ch == "'" and spec['digit_separator'] and _looks_like_digit_separator(text, i):
                i += 1
                continue
            i = _skip_quoted(text, i, ch)
            continue
        if ch == '`' and spec['backtick']:
            i = _skip_quoted(text, i, '`')
            continue
        i += 1

    line_starts = [0]
    line_starts.extend(match.end() for match in re.finditer('\n', text))
    for comment in comments:
        comment['start_row'] = bisect_right(line_starts, comment['start'])
        comment['start_col'] = comment['start'] - line_starts[comment['start_row'] - 1]
        last = max(comment['start'], comment['end'] - 1)
        comment['end_row'] = bisect_right(line_starts, last)
        comment['end_col'] = comment['end'] - line_starts[comment['end_row'] - 1]
    return comments


def find_comments():
    result = []
    for comment in _scan_comments(code):
        token_text = code[comment['start']:comment['end']]
        if comment['kind'] == 'line' and comment['start_row'] == 1 and token_text.startswith('#!'):
            continue
        if (PROFILE['key'] == 'python' and comment['start_row'] <= 2 and
                re.match(r'#.*?coding[:=]', token_text)):
            continue
        result.append(comment)
    return result


def parse_lines(text):
    """支持 3 / 5-10 / 3,8,12-15"""
    total = len(code.rstrip('\n').split('\n'))
    rows = set()
    for part in re.split(r'[,，、\s]+', re.sub(r'\s*[-~－～到]\s*', '-', text.strip())):
        if not part:
            continue
        m = re.fullmatch(r'(\d+)(?:-(\d+))?', part)
        if not m:
            raise ValueError(f'看不懂的行号：{part}')
        start, end = int(m[1]), int(m[2] or m[1])
        if not 1 <= start <= end <= total:
            raise ValueError(f'行号超出范围：{part}（文件共 {total} 行）')
        rows.update(range(start, end + 1))
    if not rows:
        raise ValueError('没有输入行号')
    return rows


def ask_lines(prompt):
    while True:
        try:
            return parse_lines(input(prompt))
        except ValueError as e:
            print(e)


def _comment_key(comment):
    return comment['start_row'], comment['start_col']


def _comments_in_rows(comments, rows):
    return [i for i, comment in enumerate(comments)
            if any(comment['start_row'] <= row <= comment['end_row'] for row in rows)]


def _current_comment_text(comment):
    return code[comment['start']:comment['end']].rstrip()


def _comment_preview(text, limit=70):
    text = ' '.join(text.split())
    return text if len(text) <= limit else text[:limit - 3] + '...'


def _encode_table_text(text):
    return text.replace('\\', '\\\\').replace('\n', '\\n')


def _decode_table_text(text):
    output = []
    i = 0
    while i < len(text):
        if text[i] == '\\' and i + 1 < len(text):
            if text[i + 1] == 'n':
                output.append('\n')
                i += 2
                continue
            if text[i + 1] == '\\':
                output.append('\\')
                i += 2
                continue
        output.append(text[i])
        i += 1
    return ''.join(output)


def _normalize_comment_text(comment, text):
    text = text.strip()
    if comment['kind'] == 'line':
        marker = comment['open']
        while marker and text.startswith(marker):
            text = text[len(marker):].lstrip()
    else:
        opener, closer = comment['open'], comment['close']
        if (text.startswith(opener) and text.endswith(closer) and
                len(text) >= len(opener) + len(closer)):
            text = text[len(opener):len(text) - len(closer)].strip()
    return text


def _format_comment(comment, text):
    text = _normalize_comment_text(comment, text)
    if comment['kind'] == 'line':
        prefix = comment['open']
        return '\n'.join(prefix + (' ' + part if part else '') for part in text.split('\n'))
    body = ' ' + text + ' ' if text else ''
    return comment['open'] + body + comment['close']


def _deletion_bounds(comment):
    start, end = comment['start'], comment['end']
    line_start = code.rfind('\n', 0, start) + 1
    line_end = code.find('\n', end)
    if line_end == -1:
        line_end = len(code)
    before = code[line_start:start]
    after = code[end:line_end]
    if not before.strip() and not after.strip():
        return line_start, line_end + 1 if line_end < len(code) else line_end
    if not after.strip():
        return line_start + len(before.rstrip()), line_end
    return start, end


def edit_comments(changes, comments):
    """changes: {注释键: None 表示删除，字符串表示新内容}，从后往前一次性处理。"""
    global code
    by_key = {_comment_key(comment): comment for comment in comments}
    edits = []
    for key, text in changes.items():
        comment = by_key.get(key)
        if comment is None:
            continue
        if text is None:
            start, end = _deletion_bounds(comment)
            replacement = ''
        else:
            start, end = comment['start'], comment['end']
            replacement = _format_comment(comment, text)
        edits.append((start, end, replacement))
    for start, end, replacement in sorted(edits, key=lambda item: item[0], reverse=True):
        code = code[:start] + replacement + code[end:]


def replace_by_table(comments, selected=False):
    """第一次运行生成替换表，第二次运行按表替换；新内容留空的不改"""
    note_table = path + ('.指定行替换表.txt' if selected else '.注释替换表.txt')
    menu = '5' if selected else '4'
    if not os.path.exists(note_table):
        chosen = comments
        if selected:
            rows = ask_lines('要替换哪些行的注释（例：3 或 5-10 或 3,8,12-15）：')
            chosen = [comments[i] for i in _comments_in_rows(comments, rows)]
            if not chosen:
                print('所选行里没有注释，没有生成替换表')
                return
        with open(note_table, 'w', encoding='utf-8') as f:
            f.write(f'# 注释替换表（{PROFILE["label"]}）\n')
            f.write('# “原”不要改；“新”留空表示不改。不用写注释符号，工具会自动添加。\n')
            f.write('# “新”里的 \\n 表示换行，\\\\ 表示一个反斜杠。\n')
            for comment in chosen:
                row, col = _comment_key(comment)
                f.write(f'{row}|{col}|原={_encode_table_text(_current_comment_text(comment))}\n')
                f.write(f'{row}|{col}|新=\n\n')
        print(f'已生成 {note_table}\n在每个“新=”右边填新内容（不用写注释符号），不改的留空，'
              f'然后再运行一次，依次选 {menu}、2。')
        return

    by_key = {_comment_key(comment): comment for comment in comments}
    origin, changes = {}, {}
    with open(note_table, encoding='utf-8-sig') as f:
        for raw in f:
            line = raw.rstrip('\n')
            if not line.strip() or line.lstrip().startswith('#'):
                continue
            m = re.match(r'(\d+)(?:\|(\d+))?\|(原|新)=(.*)', line)
            if not m:
                sys.exit(f'替换表格式错误，文件未改动：{line.strip()}')
            row = int(m[1])
            col = int(m[2]) if m[2] is not None else None
            kind = m[3]
            text = _decode_table_text(m[4]) if col is not None else m[4]
            key = (row, col)
            if kind == '原':
                origin[key] = text.rstrip()
            elif text.strip():
                changes[key] = text.strip()
    if not changes:
        print('替换表里还没有填新内容，文件未改动')
        return

    stale = []
    normalized = {}
    for key, new_text in changes.items():
        comment = by_key.get(key)
        if comment is None and key[1] is None:
            # 兼容旧版 Python 注释表：只有行号，没有列号。
            candidates = [item for item in comments
                          if item['start_row'] == key[0] and item['kind'] == 'line']
            if len(candidates) == 1:
                comment = candidates[0]
        if comment is None or origin.get(key) is None:
            stale.append(key)
            continue
        if _current_comment_text(comment) != origin[key]:
            stale.append(key)
            continue
        normalized[_comment_key(comment)] = new_text
    if stale:
        labels = [f'第 {row} 行' if col is None else f'第 {row} 行第 {col} 列'
                  for row, col in sorted(stale, key=lambda item: (item[0], -1 if item[1] is None else item[1]))]
        sys.exit(f'这些位置和替换表对不上：{"、".join(labels)}\n'
                 f'代码可能改过了，请删除 {note_table} 后重新生成。文件未改动')
    if apply_changes(normalized, comments):
        os.replace(note_table, note_table + '.bak')  # 用过的表改名，下次重新生成


def apply_changes(changes, comments):
    """预览并确认后执行，执行了返回 True"""
    print('将要处理：')
    by_key = {_comment_key(comment): comment for comment in comments}
    for key in sorted(changes, key=lambda item: (item[0], item[1])):
        comment = by_key.get(key)
        if comment is None:
            continue
        old = _current_comment_text(comment)
        if changes[key] is None:
            new = '删除'
        else:
            new = '改为 ' + _comment_preview(_format_comment(comment, changes[key]))
        span = (f'第 {comment["start_row"]} 行' if comment['start_row'] == comment['end_row']
                else f'第 {comment["start_row"]}~{comment["end_row"]} 行')
        print(f'  {span} {_comment_preview(old)}  ->  {new}')
    if input('确认执行？(y/n)：').strip().lower() != 'y':
        print('已取消')
        return False
    edit_comments(changes, comments)
    print(f'处理了 {len(changes)} 条注释')
    save()
    return True


def run_comments(choice):
    comments = find_comments()
    if not comments:
        print('文件里没有可处理的注释')
        return
    changes = {}
    if choice == '2':  # 删除全部
        changes = {_comment_key(comment): None for comment in comments}
    elif choice == '3':  # 删除指定行
        rows = ask_lines('要删除哪些行的注释（例：3 或 5-10 或 3,8,12-15）：')
        selected = _comments_in_rows(comments, rows)
        changes = {_comment_key(comments[i]): None for i in selected}
    elif choice in ('4', '5'):  # 替换全部 / 替换指定行
        print('  1. 用同一个内容替换\n  2. 将每条注释改为特定内容（用替换表填写）')
        mode = input('请选择(1-2)：').strip()
        if mode == '2':
            replace_by_table(comments, selected=(choice == '5'))
            return
        if mode != '1':
            print('没有这个选项')
            return
        if choice == '4':
            text = input('新的注释内容：')
            changes = {_comment_key(comment): text for comment in comments}
        else:
            print('可以分多组输入，每组一个内容；行号直接回车结束')
            while True:
                spec = input('行号（例：3 或 5-10 或 3,8,12-15）：').strip()
                if not spec:
                    break
                try:
                    rows = parse_lines(spec)
                except ValueError as e:
                    print(e)
                    continue
                text = input('这一组的新注释内容：')
                for i in _comments_in_rows(comments, rows):
                    changes[_comment_key(comments[i])] = text
    if not changes:
        print('所选行里没有注释，文件未改动')
        return
    apply_changes(changes, comments)


# ---------------- 换行 / 空格处理 ----------------

def _total_lines():
    return len(code.rstrip('\n').split('\n'))


def _range_pair(spec, total):
    m = re.fullmatch(r'\s*(\d+)\s*[-~－～到至]\s*(\d+)\s*', spec)
    if not m:
        raise ValueError(f'看不懂的范围：{spec}')
    start, end = int(m[1]), int(m[2])
    if start > end:
        start, end = end, start
    if not 1 <= start <= end <= total:
        raise ValueError(f'行号超出范围：{spec}（文件共 {total} 行）')
    return start, end


def select_lines():
    """选择要处理的行号：单行/多个指定行/单个范围/多个范围/全部"""
    total = _total_lines()
    print(f'文件共 {total} 行，选择要处理的行：')
    print('  1. 一个/多个指定行（如 3 或 3,8,12-15）')
    print('  2. 一个行范围（第 A 行到第 B 行）')
    print('  3. 多个指定行（每行输入一个行号，直接回车结束）')
    print('  4. 多个行范围（每段输入 A-B，直接回车结束）')
    print('  5. 全部行')
    mode = input('请选择(1-5)：').strip()
    rows = set()
    if mode == '1':
        try:
            return parse_lines(input('要处理的行（如 3 或 3,8）：').strip())
        except ValueError as e:
            print(e)
            return set()
    if mode == '2':
        while True:
            spec = input(f'行范围（如 5-10，共 {total} 行）：').strip()
            try:
                start, end = _range_pair(spec, total)
                return set(range(start, end + 1))
            except ValueError as e:
                print(e)
    if mode == '3':
        print('每行输入一个行号，直接回车结束：')
        while True:
            s = input('行号：').strip()
            if not s:
                break
            try:
                n = int(s)
            except ValueError:
                print(f'看不懂的行号：{s}')
                continue
            if not 1 <= n <= total:
                print(f'行号超出范围：{n}（文件共 {total} 行）')
                continue
            rows.add(n)
        if not rows:
            print('没有输入行号')
        return rows
    if mode == '4':
        print('每段输入一个范围（如 5-10），直接回车结束：')
        while True:
            s = input('范围：').strip()
            if not s:
                break
            try:
                start, end = _range_pair(s, total)
            except ValueError as e:
                print(e)
                continue
            rows.update(range(start, end + 1))
        if not rows:
            print('没有输入范围')
        return rows
    if mode == '5':
        return set(range(1, total + 1))
    print('没有这个选项')
    return set()


def _find_newline_runs(text):
    """把连续的 \n 看成一段，记录每段的字符位置、个数和起始行号"""
    runs = []
    line_no = 1
    i, n = 0, len(text)
    while i < n:
        if text[i] == '\n':
            start = i
            while i < n and text[i] == '\n':
                i += 1
            count = i - start
            runs.append({'start': start, 'end': i, 'count': count, 'first_line': line_no})
            line_no += count
        else:
            i += 1
    return runs


def _runs_touching(text, rows):
    """返回被所选行碰到的换行段；文件末尾单个换行不算，避免误改末尾换行"""
    result = []
    for run in _find_newline_runs(text):
        if run['end'] == len(text) and run['count'] == 1:
            continue
        first = run['first_line']
        if any(first <= row <= first + run['count'] - 1 for row in rows):
            result.append(run)
    return result


def _run_label(run):
    a = run['first_line']
    b = a + run['count'] - 1
    span = f'第 {a} 行' if a == b else f'第 {a}~{b} 行'
    return f'{span}后的 {run["count"]} 个连续换行'


def _ask_match():
    print('匹配方式：')
    print('  1. 行内容与指定内容完全相同（忽略首尾空白）')
    print('  2. 行内容包含指定内容')
    m = input('请选择(1-2)：').strip()
    if m not in ('1', '2'):
        print('没有这个选项')
        return None, None
    text = input('指定内容：')
    if text == '':
        print('内容为空')
        return None, None
    return m, text


def _ask_delete_mode(kind):
    print('删除模式：')
    if kind == 'newline':
        print('  1. 删除换行：把换行删掉，前后行拼接为一行')
        print(r"     例：print('1')\n\nprint('1') -> print('1')print('1')")
        print('  2. 删除空行：只删除没有内容的行，其他行仍各占一行')
        print(r"     例：print('1')\n\nprint('1') -> print('1')\nprint('1')")
    else:
        print('  1. 删除空格：把空格删掉，两侧文字拼接（a b -> ab）')
        print('  2. 只删除只由空格组成的行（整行删除，含换行）')
    mode = input('请选择(1-2)：').strip()
    if mode not in ('1', '2'):
        print('没有这个选项')
        return None
    return mode


def _finish(new_code, summary):
    global code
    if new_code == code:
        print('没有需要修改的地方，文件未改动')
        return False
    print('将要处理：')
    for s in summary:
        print('  ' + s)
    if input('确认执行？(y/n)：').strip().lower() != 'y':
        print('已取消')
        return False
    code = new_code
    print(f'处理了 {len(summary)} 处')
    save()
    return True


def _replace_table_path(kind):
    return path + ('.换行替换表.txt' if kind == 'newline' else '.空格替换表.txt')


def _generate_replace_table(kind, rows, mode):
    lines = code.split('\n')
    entries = []
    if kind == 'newline':
        for run in _runs_touching(code, rows):
            first, count = run['first_line'], run['count']
            hit = sorted(row for row in rows if first <= row <= first + count - 1)
            if hit:
                entries.append((hit[0], lines[hit[0] - 1]))
    else:
        for row in sorted(rows):
            if ' ' in lines[row - 1]:
                entries.append((row, lines[row - 1]))
    if not entries:
        print('所选行里没有可替换的换行/空格，没有生成替换表')
        return
    table_path = _replace_table_path(kind)
    with open(table_path, 'w', encoding='utf-8') as f:
        f.write(f'# 替换模式={mode}\n')
        f.write('# 在“新=”右边填写替换内容（不填表示不改），保存后重新运行本工具选同一项即可应用\n')
        for key, orig in entries:
            f.write(f'{key}|原={orig}\n{key}|新=\n\n')
    print(f'已生成 {table_path}')
    print('请打开该文件，在“新=”右边填内容，保存后重新运行本工具，选同一项。')


def _apply_replace_table(kind):
    table_path = _replace_table_path(kind)
    mode = '1'
    origin, changes = {}, {}
    with open(table_path, encoding='utf-8-sig') as f:
        for raw in f:
            line = raw.rstrip('\n')
            m = re.match(r'#\s*替换模式\s*=\s*([12])\s*$', line)
            if m:
                mode = m[1]
                continue
            if not line.strip() or line.lstrip().startswith('#'):
                continue
            m = re.match(r'(\d+)\|(原|新)=(.*)', line)
            if not m:
                sys.exit(f'替换表格式错误，文件未改动：{line}')
            row, k, text = int(m[1]), m[2], m[3]
            if k == '原':
                origin[row] = text
            elif text.strip():
                changes[row] = text.strip()
    if not changes:
        print('替换表里还没有填新内容，文件未改动')
        return
    lines = code.split('\n')
    stale = [row for row in changes
             if row < 1 or row > len(lines) or lines[row - 1] != origin.get(row)]
    if stale:
        sys.exit(f'这些行和替换表对不上：{sorted(stale)}\n代码可能改过了，请把 {table_path} '
                 f'改名为 .bak 后重新生成。文件未改动')
    if kind == 'newline':
        pairs, used, summary = [], set(), []
        for row in sorted(changes):
            x = changes[row]
            cands = _runs_touching(code, [row])
            if not cands:
                sys.exit(f'第 {row} 行没有可替换的换行，文件未改动')
            run = cands[0]
            if run['start'] in used:
                print(f'第 {row} 行和前面的行属于同一处换行，只替换一次')
                continue
            used.add(run['start'])
            pairs.append((run, x if mode == '1' else '\n' + x + '\n'))
            summary.append(f'{_run_label(run)} -> 替换为「{x}」')
        new_code = code
        for run, rep in sorted(pairs, key=lambda p: p[0]['start'], reverse=True):
            new_code = new_code[:run['start']] + rep + new_code[run['end']:]
    else:
        new_lines = list(lines)
        summary = []
        for row in sorted(changes):
            x = changes[row]
            rep = x if mode == '1' else '\n' + x + '\n'
            line = new_lines[row - 1]
            if ' ' not in line:
                continue
            new_lines[row - 1] = re.sub(r' +', lambda m: rep, line)
            summary.append(f'第 {row} 行的空格 -> 替换为「{x}」')
        if not summary:
            print('替换表对应的行里没有空格，文件未改动')
            return
        new_code = '\n'.join(new_lines)
    if _finish(new_code, summary):
        os.replace(table_path, table_path + '.bak')


def _newline_action(rows):
    global code
    lines = code.split('\n')
    print('处理规则：')
    print('  1. 不筛选，处理所选行的换行')
    print('  2. 仅删除特定内容并删除换行（只处理内容匹配的行）')
    print('  3. 仅删除没有任何内容的换行（只处理空行）')
    print('  4. 将换行替换为特定内容')
    rule = input('请选择(1-4)：').strip()
    if rule not in ('1', '2', '3', '4'):
        print('没有这个选项')
        return
    if rule == '4':
        _replace_flow_newline(rows)
        return

    match = target_text = None
    if rule == '1':
        target_rows = sorted(rows)
    elif rule == '2':
        match, target_text = _ask_match()
        if match is None:
            return
    mode = _ask_delete_mode('newline')
    if mode is None:
        return
    if rule == '2':
        target_rows = []
        for row in sorted(rows):
            line = lines[row - 1]
            ok = line.strip() == target_text.strip() if match == '1' else target_text in line
            if ok:
                target_rows.append(row)
        if not target_rows:
            print('所选行里没有符合的行，文件未改动')
            return
    elif rule == '3':
        target_rows = [row for row in sorted(rows) if lines[row - 1].strip() == '']
        if not target_rows:
            print('所选行里没有空行，文件未改动')
            return

    if rule == '2':
        new_lines = list(lines)
        summary = []
        for row in sorted(target_rows, reverse=True):
            idx = row - 1
            new_lines[idx] = '' if match == '1' else new_lines[idx].replace(target_text, '')
            if mode == '1':
                q = idx + 1
                while q < len(new_lines) and new_lines[q] == '':
                    q += 1
                if q < len(new_lines):
                    new_lines[idx:q + 1] = [new_lines[idx] + new_lines[q]]
                else:
                    new_lines[idx:q] = [new_lines[idx]]
                summary.append(f'第 {row} 行：删除指定内容并去掉该行换行，下一行接上来')
            else:
                if new_lines[idx].strip() == '':
                    del new_lines[idx]
                    summary.append(f'第 {row} 行：删除指定内容后变成空行，整行删除')
                else:
                    summary.append(f'第 {row} 行：只删除指定内容，保留这一行')
        summary.reverse()
        _finish('\n'.join(new_lines), summary)
        return

    if mode == '1':
        runs = _runs_touching(code, target_rows)
        if not runs:
            print('所选行没有可删除的换行，文件未改动')
            return
        new_code = code
        for run in sorted(runs, key=lambda r: r['start'], reverse=True):
            new_code = new_code[:run['start']] + new_code[run['end']:]
        summary = [f'{_run_label(run)} -> 删除（前后拼接）'
                   for run in sorted(runs, key=lambda r: r['start'])]
        _finish(new_code, summary)
    else:
        to_del = [row for row in target_rows if lines[row - 1].strip() == '']
        if not to_del:
            print('所选行里没有空行，文件未改动')
            return
        new_lines = list(lines)
        for row in sorted(to_del, reverse=True):
            del new_lines[row - 1]
        summary = [f'第 {row} 行（空行）-> 删除整行' for row in sorted(to_del)]
        _finish('\n'.join(new_lines), summary)


def _replace_flow_newline(rows):
    print('替换模式：')
    print("  1. 同一行拼接：print('1')分割print('1')")
    print(r"  2. 内容单独一行：print('1')\n分割\nprint('1')")
    mode = input('请选择(1-2)：').strip()
    if mode not in ('1', '2'):
        print('没有这个选项')
        return
    print('替换内容模式：')
    print('  1. 所有换行用同一个内容（只输入一次）')
    print('  2. 每处换行用不同内容（生成替换表，分两次运行）')
    cmode = input('请选择(1-2)：').strip()
    if cmode not in ('1', '2'):
        print('没有这个选项')
        return
    if cmode == '2':
        _generate_replace_table('newline', rows, mode)
        return
    text = input('替换成什么内容：')
    if text == '':
        print('内容为空')
        return
    runs = _runs_touching(code, rows)
    if not runs:
        print('所选行没有可替换的换行，文件未改动')
        return
    rep = text if mode == '1' else '\n' + text + '\n'
    new_code = code
    for run in sorted(runs, key=lambda r: r['start'], reverse=True):
        new_code = new_code[:run['start']] + rep + new_code[run['end']:]
    summary = [f'{_run_label(run)} -> 替换为「{text}」'
               + ('（同一行）' if mode == '1' else '（单独一行）')
               for run in sorted(runs, key=lambda r: r['start'])]
    _finish(new_code, summary)


def _space_action(rows):
    global code
    lines = code.split('\n')
    print('处理规则：')
    print('  1. 不筛选，处理所选行的空格')
    print('  2. 仅删除特定内容并删除空格（只处理内容匹配的行）')
    print('  3. 仅删除没有任何内容的空格（只处理只含空格的行）')
    print('  4. 将空格替换为特定内容')
    rule = input('请选择(1-4)：').strip()
    if rule not in ('1', '2', '3', '4'):
        print('没有这个选项')
        return
    if rule == '4':
        _replace_flow_space(rows)
        return

    match = target_text = None
    if rule == '1':
        target_rows = sorted(rows)
    elif rule == '2':
        match, target_text = _ask_match()
        if match is None:
            return
    mode = _ask_delete_mode('space')
    if mode is None:
        return
    if rule == '2':
        target_rows = []
        for row in sorted(rows):
            line = lines[row - 1]
            ok = line.strip() == target_text.strip() if match == '1' else target_text in line
            if ok:
                target_rows.append(row)
        if not target_rows:
            print('所选行里没有符合的行，文件未改动')
            return
    elif rule == '3':
        target_rows = [row for row in sorted(rows) if re.fullmatch(r' +', lines[row - 1])]
        if not target_rows:
            print('所选行里没有只含空格的行，文件未改动')
            return

    new_lines = list(lines)
    summary = []
    if rule == '2' and mode == '1':
        for row in target_rows:
            idx = row - 1
            line = new_lines[idx]
            new = '' if match == '1' else line.replace(target_text, '')
            new = new.replace(' ', '')
            if new != line:
                new_lines[idx] = new
                summary.append(f'第 {row} 行：删除空格' + ('' if match == '1' else '和指定内容'))
    elif rule == '2' and mode == '2':
        for row in target_rows:
            idx = row - 1
            new_lines[idx] = '' if match == '1' else new_lines[idx].replace(target_text, '')
        to_del = [row for row in target_rows if new_lines[row - 1].strip() == '']
        for row in sorted(to_del, reverse=True):
            del new_lines[row - 1]
        summary = [f'第 {row} 行：删除指定内容' + ('后整行删除' if row in to_del else '，保留该行')
                   for row in target_rows]
    elif mode == '1':
        for row in target_rows:
            idx = row - 1
            line = new_lines[idx]
            new = line.replace(' ', '')
            if new != line:
                new_lines[idx] = new
                summary.append(f'第 {row} 行：删除空格')
    else:
        to_del = [row for row in target_rows if re.fullmatch(r' +', new_lines[row - 1])]
        if not to_del:
            print('所选行里没有只含空格的行，文件未改动')
            return
        for row in sorted(to_del, reverse=True):
            del new_lines[row - 1]
        summary = [f'第 {row} 行（只含空格）-> 删除整行' for row in sorted(to_del)]

    if not summary:
        print('所选行没有需要修改的空格，文件未改动')
        return
    _finish('\n'.join(new_lines), summary)


def _replace_flow_space(rows):
    print('替换模式：')
    print('  1. 同一行替换：a b -> a分割b')
    print(r'  2. 内容单独一行：a b -> a\n分割\nb')
    mode = input('请选择(1-2)：').strip()
    if mode not in ('1', '2'):
        print('没有这个选项')
        return
    print('替换内容模式：')
    print('  1. 所有空格用同一个内容（只输入一次）')
    print('  2. 每行用不同内容（生成替换表，分两次运行）')
    cmode = input('请选择(1-2)：').strip()
    if cmode not in ('1', '2'):
        print('没有这个选项')
        return
    if cmode == '2':
        _generate_replace_table('space', rows, mode)
        return
    text = input('替换成什么内容：')
    if text == '':
        print('内容为空')
        return
    rep = text if mode == '1' else '\n' + text + '\n'
    lines = code.split('\n')
    new_lines = list(lines)
    summary = []
    for row in sorted(rows):
        line = lines[row - 1]
        if ' ' not in line:
            continue
        new_lines[row - 1] = re.sub(r' +', lambda m: rep, line)
        summary.append(f'第 {row} 行的空格 -> 替换为「{text}」'
                       + ('（同一行）' if mode == '1' else '（单独一行）'))
    if not summary:
        print('所选行里没有空格，文件未改动')
        return
    _finish('\n'.join(new_lines), summary)


def run_whitespace(kind):
    table_path = _replace_table_path(kind)
    if os.path.exists(table_path):
        print(f'发现未应用的替换表：{table_path}')
        print('  1. 应用该表')
        print('  2. 把该表改名为 .bak，重新开始')
        c = input('请选择(1-2)：').strip()
        if c == '1':
            _apply_replace_table(kind)
            return
        if c == '2':
            os.replace(table_path, table_path + '.bak')
            print('旧表已改名为 .bak')
        else:
            print('没有这个选项')
            return
    rows = select_lines()
    if not rows:
        return
    if kind == 'newline':
        _newline_action(rows)
    else:
        _space_action(rows)


def _keystream(password, length):
    """用密码生成一段等长的伪随机字节，用来和数据异或（不依赖第三方加密库）"""
    out = bytearray()
    counter = 0
    while len(out) < length:
        out += hashlib.sha256(password.encode('utf-8') + counter.to_bytes(4, 'big')).digest()
        counter += 1
    return bytes(out[:length])


def _xor(data, key):
    return bytes(a ^ b for a, b in zip(data, key))


ENVELOPE_BEGIN = '>>> TOOLBOX_ENCRYPTED_SOURCE_V1'
ENVELOPE_END = '<<< TOOLBOX_ENCRYPTED_SOURCE_V1'
_DEFAULT_EXTENSIONS = {
    'python': '.py', 'c': '.c', 'cpp': '.cpp', 'sh': '.sh', 'lua': '.lua',
    'javascript': '.js', 'typescript': '.ts', 'java': '.java', 'csharp': '.cs',
    'go': '.go', 'r': '.r', 'sql': '.sql', 'css': '.css',
}
_GENERIC_ENCRYPT_PROFILES = {
    '1': ('轻度混淆（仅 Base64，无密码，最容易被还原）',
          dict(method='b64', compressed=False, password=False)),
    '2': ('密码加密（RC4 + Base64，需要运行密码，强度一般）',
          dict(method='rc4', compressed=False, password=True)),
    '3': ('综合加密（RC4 + gzip 压缩 + Base64，需要运行密码）',
          dict(method='rc4', compressed=True, password=True)),
}


def _ask_secret(prompt, confirm=False):
    """优先读取 TOOLBOX_PASSWORD，便于自动化；否则交互式输入。"""
    value = os.environ.get('TOOLBOX_PASSWORD')
    if value is None:
        value = getpass.getpass(prompt).strip()
        if confirm and getpass.getpass('再输入一次确认：').strip() != value:
            sys.exit('两次密码不一致，文件未生成')
    else:
        value = value.strip()
    if not value:
        sys.exit('密码为空')
    return value


def _rc4(data, password):
    key = password.encode('utf-8') if isinstance(password, str) else password
    if not key:
        raise ValueError('密码为空')
    box = list(range(256))
    j = 0
    for i in range(256):
        j = (j + box[i] + key[i % len(key)]) & 255
        box[i], box[j] = box[j], box[i]
    output = bytearray()
    i = j = 0
    for byte in data:
        i = (i + 1) & 255
        j = (j + box[i]) & 255
        box[i], box[j] = box[j], box[i]
        output.append(byte ^ box[(box[i] + box[j]) & 255])
    return bytes(output)


def _unique_output_path(base_noext, suffix, extension):
    out_path = base_noext + suffix + extension
    number = 1
    while os.path.exists(out_path):
        out_path = f'{base_noext}{suffix}_{number}{extension}'
        number += 1
    return out_path


def _default_extension_for_language(language):
    return _DEFAULT_EXTENSIONS.get(language, '.txt')


def _envelope_block(meta, payload_b64, prefix=''):
    lines = [
        ENVELOPE_BEGIN,
        f'LANGUAGE={meta["LANGUAGE"]}',
        f'SOURCE={meta["SOURCE"]}',
        f'METHOD={meta["METHOD"]}',
        f'COMPRESSED={meta["COMPRESSED"]}',
        f'PASSWORD={meta["PASSWORD"]}',
        f'SHA256={meta["SHA256"]}',
        'DATA_BEGIN',
    ]
    lines.extend(payload_b64[i:i + 96] for i in range(0, len(payload_b64), 96) or [''])
    lines.extend(('DATA_END', ENVELOPE_END))
    if prefix:
        return '\n'.join((prefix + ' ' + line).rstrip() for line in lines)
    return '\n'.join(lines)


def _parse_envelope(text):
    """从加密包或自解密运行器中读取元数据和 Base64 数据。"""
    lines = text.splitlines()
    begin = None
    prefix = ''
    for index, line in enumerate(lines):
        position = line.find(ENVELOPE_BEGIN)
        if position != -1:
            begin = index
            prefix = line[:position].strip()
            break
    if begin is None:
        return None

    def strip_prefix(line):
        value = line.strip()
        if prefix and value.startswith(prefix):
            value = value[len(prefix):].strip()
        return value

    meta = {}
    chunks = []
    in_data = False
    data_done = False
    end_seen = False
    for line in lines[begin + 1:]:
        value = strip_prefix(line)
        if ENVELOPE_END in value:
            end_seen = True
            break
        if value == 'DATA_BEGIN':
            in_data = True
            continue
        if value == 'DATA_END':
            in_data = False
            data_done = True
            continue
        if in_data:
            chunks.append(re.sub(r'\s+', '', value))
        elif '=' in value:
            key, raw = value.split('=', 1)
            meta[key.strip()] = raw.strip()
    if not end_seen or not data_done:
        return None
    return meta, ''.join(chunks)


def _decrypt_envelope(meta, payload_b64):
    method = meta.get('METHOD', 'b64')
    if method not in ('b64', 'rc4'):
        sys.exit('未知的加密方式')
    try:
        data = base64.b64decode(payload_b64, validate=True)
    except Exception:
        sys.exit('加密数据损坏或格式错误')
    if meta.get('PASSWORD') == '1':
        data = _rc4(data, _ask_secret('密码：'))
    elif method == 'rc4':
        sys.exit('加密包缺少密码标记')
    if meta.get('COMPRESSED') == '1':
        try:
            data = gzip.decompress(data)
        except Exception:
            sys.exit('密码错误或文件已损坏')
    expected = meta.get('SHA256', '').strip().lower()
    if expected and hashlib.sha256(data).hexdigest() != expected:
        sys.exit('密码错误或文件已损坏')
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        sys.exit('密码错误或文件已损坏')


def _runtime_wrapper_kind(flags):
    key = PROFILE['key']
    extension = os.path.splitext(path)[1].lower()
    if key == 'sh':
        return 'shell'
    if key == 'lua':
        return 'lua' if not flags['compressed'] else None
    if key == 'javascript' and extension in ('.js', '.cjs'):
        if re.search(r'(?m)^[ \t]*(?:import[ \t]+|export[ \t]+)|import\.meta', code):
            return None
        return 'javascript'
    return None


def _make_shell_wrapper(meta, payload_b64, flags, desc):
    extension = os.path.splitext(path)[1].lower()
    first_line = code.split('\n', 1)[0].lower()
    shell_name = ''
    if first_line.startswith('#!'):
        for name in ('bash', 'zsh', 'ksh', 'dash', 'sh'):
            if re.search(r'\b' + name + r'\b', first_line):
                shell_name = name
                break
    if not shell_name:
        shell_name = {'.bash': 'bash', '.zsh': 'zsh', '.ksh': 'ksh'}.get(extension, 'sh')
    lines = [
        '#!/usr/bin/env ' + shell_name,
        f'# 由 py工具箱 加密生成，方式：{desc}',
        '# 运行环境需要 python3 或 python；原文件未改动。',
        _envelope_block(meta, payload_b64, '#'),
        '',
        'if command -v python3 >/dev/null 2>&1; then _TB_PY=python3; else _TB_PY=python; fi',
        "_TB_CODE=$(\"$_TB_PY\" - <<'PY'",
        'import base64, getpass, gzip, hashlib, os, sys',
        f"tb_data = '{payload_b64}'",
        f"tb_password = {bool(flags['password'])}",
        f"tb_compressed = {bool(flags['compressed'])}",
        f"tb_sha = '{meta['SHA256']}'",
        'data = base64.b64decode(tb_data)',
        'if tb_password:',
        "    password = os.environ.get('TOOLBOX_PASSWORD')",
        '    if password is None:',
        "        password = getpass.getpass('密码：')",
        '    if not password:',
        "        sys.exit('密码为空')",
        "    key = password.encode('utf-8')",
        '    s = list(range(256))',
        '    j = 0',
        '    for i in range(256):',
        '        j = (j + s[i] + key[i % len(key)]) & 255',
        '        s[i], s[j] = s[j], s[i]',
        '    out = bytearray()',
        '    i = j = 0',
        '    for b in data:',
        '        i = (i + 1) & 255',
        '        j = (j + s[i]) & 255',
        '        s[i], s[j] = s[j], s[i]',
        '        out.append(b ^ s[(s[i] + s[j]) & 255])',
        '    data = bytes(out)',
        'if tb_compressed:',
        '    try:',
        '        data = gzip.decompress(data)',
        '    except Exception:',
        "        sys.exit('密码错误或文件已损坏')",
        'if hashlib.sha256(data).hexdigest() != tb_sha:',
        "    sys.exit('密码错误或文件已损坏')",
        'sys.stdout.buffer.write(data)',
        'PY',
        ') || exit 1',
        'eval "$_TB_CODE"',
        '',
    ]
    return '\n'.join(lines)


def _make_lua_wrapper(meta, payload_b64, flags, desc):
    lines = [
        '-- 由 py工具箱 加密生成，方式：' + desc,
        '-- 原文件未改动；这是自解密运行器。',
        _envelope_block(meta, payload_b64, '--'),
        '',
        f'local _TB_DATA = "{payload_b64}"',
        f"local _TB_PASSWORD = {'true' if flags['password'] else 'false'}",
        "local _TB_B64 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'",
        'local _TB_VAL = {}',
        'for i = 1, 64 do _TB_VAL[_TB_B64:sub(i, i)] = i - 1 end',
        'local function tb_b64decode(s)',
        '    local out = {}',
        '    for i = 1, #s, 4 do',
        '        local c1 = _TB_VAL[s:sub(i, i)] or 0',
        '        local c2 = _TB_VAL[s:sub(i + 1, i + 1)] or 0',
        '        local c3 = _TB_VAL[s:sub(i + 2, i + 2)] or 0',
        '        local c4 = _TB_VAL[s:sub(i + 3, i + 3)] or 0',
        "        local ch3 = s:sub(i + 2, i + 2)",
        "        local ch4 = s:sub(i + 3, i + 3)",
        '        out[#out + 1] = string.char((c1 * 4 + math.floor(c2 / 16)) % 256)',
        "        if ch3 ~= '=' and ch3 ~= '' then",
        '            out[#out + 1] = string.char(((c2 % 16) * 16 + math.floor(c3 / 4)) % 256)',
        "            if ch4 ~= '=' and ch4 ~= '' then",
        '                out[#out + 1] = string.char(((c3 % 4) * 64 + c4) % 256)',
        '            end',
        '        end',
        '    end',
        '    return table.concat(out)',
        'end',
        'local function tb_bxor(a, b)',
        '    local result, bit = 0, 1',
        '    while a > 0 or b > 0 do',
        '        local aa, bb = a % 2, b % 2',
        '        if aa ~= bb then result = result + bit end',
        '        a = math.floor(a / 2)',
        '        b = math.floor(b / 2)',
        '        bit = bit * 2',
        '    end',
        '    return result',
        'end',
        'local function tb_rc4(data, key)',
        '    local s = {}',
        '    for i = 0, 255 do s[i] = i end',
        '    local j = 0',
        '    local klen = #key',
        '    if klen == 0 then return nil end',
        '    for i = 0, 255 do',
        '        j = (j + s[i] + string.byte(key, (i % klen) + 1)) % 256',
        '        s[i], s[j] = s[j], s[i]',
        '    end',
        '    local out = {}',
        '    local i = 0',
        '    j = 0',
        '    for p = 1, #data do',
        '        i = (i + 1) % 256',
        '        j = (j + s[i]) % 256',
        '        s[i], s[j] = s[j], s[i]',
        '        out[#out + 1] = string.char(tb_bxor(string.byte(data, p), s[(s[i] + s[j]) % 256]))',
        '    end',
        '    return table.concat(out)',
        'end',
        'local function run(password, ...)',
        '    local data = tb_b64decode(_TB_DATA)',
        '    if _TB_PASSWORD then',
        "        if not password or password == '' then",
        "            io.stderr:write('密码为空\\n')",
        '            os.exit(1)',
        '        end',
        '        data = tb_rc4(data, password)',
        '        if not data then',
        "            io.stderr:write('密码为空\\n')",
        '            os.exit(1)',
        '        end',
        '    end',
        "    if data:sub(1, 2) == '#!' then",
        '        local nl = data:find("\\n", 1, true)',
        '        if nl then data = data:sub(nl + 1) else data = "" end',
        '    end',
        '    local loader = loadstring or load',
        "    local fn, err = loader(data, '=encrypted')",
        '    if not fn then',
        "        io.stderr:write('密码错误或文件已损坏: ', tostring(err), '\\n')",
        '        os.exit(1)',
        '    end',
        '    return fn(...)',
        'end',
        'if not _TB_PASSWORD then',
        '    run(nil, ...)',
        'else',
        "    local password = os.getenv('TOOLBOX_PASSWORD')",
        '    if not password then',
        "        io.stderr:write('密码：')",
        '        io.stderr:flush()',
        "        local tty = io.open('/dev/tty', 'r')",
        "        if tty then password = tty:read('*l'); tty:close() else password = io.read('*l') end",
        '    end',
        '    run(password, ...)',
        'end',
        '',
    ]
    return '\n'.join(lines)


def _make_javascript_wrapper(meta, payload_b64, flags, desc):
    lines = [
        '#!/usr/bin/env node',
        '// 由 py工具箱 加密生成，方式：' + desc,
        '// 原文件未改动；这是 CommonJS 自解密运行器。',
        _envelope_block(meta, payload_b64, '//'),
        '',
        f'const _TB_DATA = "{payload_b64}";',
        f"const _TB_PASSWORD = {'true' if flags['password'] else 'false'};",
        f"const _TB_COMPRESSED = {'true' if flags['compressed'] else 'false'};",
        f"const _TB_SHA = '{meta['SHA256']}';",
        "const zlib = require('zlib');",
        "const crypto = require('crypto');",
        "const vm = require('vm');",
        'function rc4(data, key) {',
        '  const s = new Array(256);',
        '  for (let i = 0; i < 256; i++) s[i] = i;',
        '  let j = 0;',
        '  for (let i = 0; i < 256; i++) {',
        '    j = (j + s[i] + key[i % key.length]) & 255;',
        '    [s[i], s[j]] = [s[j], s[i]];',
        '  }',
        '  const out = Buffer.alloc(data.length);',
        '  let i = 0;',
        '  j = 0;',
        '  for (let p = 0; p < data.length; p++) {',
        '    i = (i + 1) & 255;',
        '    j = (j + s[i]) & 255;',
        '    [s[i], s[j]] = [s[j], s[i]];',
        '    out[p] = data[p] ^ s[(s[i] + s[j]) & 255];',
        '  }',
        '  return out;',
        '}',
        'function run(password) {',
        "  if (_TB_PASSWORD && password.length === 0) {",
        "    console.error('密码为空');",
        '    process.exit(1);',
        '  }',
        "  let data = Buffer.from(_TB_DATA, 'base64');",
        "  if (_TB_PASSWORD) data = rc4(data, Buffer.from(password, 'utf8'));",
        '  if (_TB_COMPRESSED) {',
        '    try {',
        '      data = zlib.gunzipSync(data);',
        '    } catch (error) {',
        "      console.error('密码错误或文件已损坏');",
        '      process.exit(1);',
        '    }',
        '  }',
        "  if (crypto.createHash('sha256').update(data).digest('hex') !== _TB_SHA) {",
        "    console.error('密码错误或文件已损坏');",
        '    process.exit(1);',
        '  }',
        "  let src = data.toString('utf8');",
        "  if (src.startsWith('#!')) src = src.replace(/^#![^\\n]*\\n?/, '');",
        '  global.require = require;',
        '  global.module = module;',
        '  global.exports = module.exports;',
        '  global.__filename = process.argv[1];',
        '  global.__dirname = __dirname;',
        '  vm.runInThisContext(src, {filename: process.argv[1]});',
        '}',
        'if (!_TB_PASSWORD) {',
        "  run('');",
        '} else if (process.env.TOOLBOX_PASSWORD !== undefined) {',
        '  run(process.env.TOOLBOX_PASSWORD);',
        '} else {',
        "  const readline = require('readline');",
        "  const rl = readline.createInterface({input: process.stdin, output: process.stderr});",
        "  rl.question('密码：', (answer) => {",
        '    rl.close();',
        '    run(answer);',
        '  });',
        '}',
        '',
    ]
    return '\n'.join(lines)


_ENCRYPT_PROFILES = {
    '1': ('轻度混淆（仅 Base64，无密码，速度最快，最容易被还原）', dict(marshal=False, zlib=False, password=False)),
    '2': ('压缩混淆（zlib 压缩 + Base64，体积更小，源码仍可还原）', dict(marshal=False, zlib=True, password=False)),
    '3': ('字节码混淆（编译成字节码再加密，看不到源码，但要求运行环境的 Python 版本和加密时一致）',
          dict(marshal=True, zlib=False, password=False)),
    '4': ('密码加密（不编译字节码，只是加了密码锁，需要运行密码，源码本身强度一般）',
          dict(marshal=False, zlib=False, password=True)),
    '5': ('综合加密（字节码 + 压缩 + 密码，这几种里强度最高，同样要求 Python 版本一致）',
          dict(marshal=True, zlib=True, password=True)),
}


def encrypt_python_code():
    print('可选的加密方式：')
    for key, (desc, _) in _ENCRYPT_PROFILES.items():
        print(f'  {key}. {desc}')
    print('提醒：Python 是解释型语言，这几种方式本质都是混淆，能挡住随手打开文件看源码，'
          '挡不住存心反编译的人，请按需要选择，不要当成绝对安全。')
    choice = input('请选择(1-5)：').strip()
    if choice not in _ENCRYPT_PROFILES:
        print('没有这个选项')
        return
    desc, flags = _ENCRYPT_PROFILES[choice]
    password = None
    if flags['password']:
        password = _ask_secret('设置运行密码：', confirm=True)

    try:
        data = marshal.dumps(compile(code, path, 'exec')) if flags['marshal'] else code.encode('utf-8')
    except SyntaxError as e:
        sys.exit(f'文件有语法错误，未能编译成字节码：第 {e.lineno} 行，{e.msg}')
    if flags['zlib']:
        data = zlib.compress(data, 9)
    if flags['password']:
        data = _xor(data, _keystream(password, len(data)))
    b85 = base64.b85encode(data).decode('ascii')

    base_noext = os.path.splitext(path)[0]
    out_path = base_noext + '_加密.py'
    n = 1
    while os.path.exists(out_path):
        out_path = f'{base_noext}_加密_{n}.py'
        n += 1

    lines = [
        f'# 由原文件加密生成，方式：{desc}',
        '# 原文件内容未改动，这是单独的可运行文件',
        'import base64, getpass, hashlib, marshal, sys, zlib',
        '',
        f'_FLAGS = {flags!r}',
        f'_DATA = {b85!r}',
        '',
        'def _keystream(password, length):',
        "    out = bytearray()",
        "    counter = 0",
        "    while len(out) < length:",
        "        out += hashlib.sha256(password.encode('utf-8') + counter.to_bytes(4, 'big')).digest()",
        "        counter += 1",
        "    return bytes(out[:length])",
        '',
        'def _xor(data, key):',
        '    return bytes(a ^ b for a, b in zip(data, key))',
        '',
        'data = base64.b85decode(_DATA)',
        'if _FLAGS["password"]:',
        "    data = _xor(data, _keystream(getpass.getpass('密码：'), len(data)))",
        'if _FLAGS["zlib"]:',
        '    try:',
        '        data = zlib.decompress(data)',
        '    except zlib.error:',
        "        sys.exit('密码错误或文件已损坏')",
        'if _FLAGS["marshal"]:',
        '    try:',
        '        code_obj = marshal.loads(data)',
        '    except ValueError:',
        "        sys.exit('密码错误，或加密时的 Python 版本和现在不一致')",
        'else:',
        '    try:',
        "        code_obj = compile(data.decode('utf-8'), '<encrypted>', 'exec')",
        '    except UnicodeDecodeError:',
        "        sys.exit('密码错误')",
        "exec(code_obj, {'__name__': '__main__'})",
        '',
    ]
    with open(out_path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))
    print(f'已生成加密文件：{out_path}')


def encrypt_code():
    if PROFILE['key'] == 'python':
        encrypt_python_code()
        return

    print(f'当前语言：{PROFILE["label"]}。可选的加密方式：')
    for key, (desc, _) in _GENERIC_ENCRYPT_PROFILES.items():
        print(f'  {key}. {desc}')
    print('提醒：内置方式用于防止直接查看源码，保护强度有限。')
    choice = input('请选择(1-3)：').strip()
    if choice not in _GENERIC_ENCRYPT_PROFILES:
        print('没有这个选项')
        return
    desc, flags = _GENERIC_ENCRYPT_PROFILES[choice]
    password = _ask_secret('设置运行密码：', confirm=True) if flags['password'] else None

    raw = code.encode('utf-8')
    meta = {
        'LANGUAGE': PROFILE['key'],
        'SOURCE': os.path.basename(path),
        'METHOD': flags['method'],
        'COMPRESSED': '1' if flags['compressed'] else '0',
        'PASSWORD': '1' if flags['password'] else '0',
        'SHA256': hashlib.sha256(raw).hexdigest(),
    }
    data = raw
    if flags['compressed']:
        data = gzip.compress(data, 9)
    if flags['password']:
        data = _rc4(data, password)
    payload_b64 = base64.b64encode(data).decode('ascii')

    base_noext = os.path.splitext(path)[0]
    wrapper_kind = _runtime_wrapper_kind(flags)
    if wrapper_kind:
        if wrapper_kind == 'shell':
            extension = os.path.splitext(path)[1].lower() or '.sh'
            content = _make_shell_wrapper(meta, payload_b64, flags, desc)
            note = '运行环境需要 python3 或 python。'
        elif wrapper_kind == 'lua':
            extension = '.lua'
            content = _make_lua_wrapper(meta, payload_b64, flags, desc)
            note = '用 lua 直接运行；密码可通过 TOOLBOX_PASSWORD 环境变量提供。'
        else:
            extension = '.cjs'
            content = _make_javascript_wrapper(meta, payload_b64, flags, desc)
            note = '用 node 直接运行；密码可通过 TOOLBOX_PASSWORD 环境变量提供。'
        out_path = _unique_output_path(base_noext, '_加密', extension)
        with open(out_path, 'w', encoding='utf-8', newline='\n') as f:
            f.write(content)
        print(f'已生成自解密运行文件：{out_path}\n{note}')
    else:
        out_path = _unique_output_path(base_noext, '_加密', '.enc')
        with open(out_path, 'w', encoding='utf-8', newline='\n') as f:
            f.write(_envelope_block(meta, payload_b64) + '\n')
        print(f'已生成加密源码包：{out_path}')
        print('这个文件是加密源码包：先用本工具菜单 7 还原，再编译或运行。')


def decrypt_file():
    enc_path = input('要解密的文件路径：').strip().strip('"')
    try:
        with open(enc_path, encoding='utf-8-sig') as f:
            enc_text = f.read()
    except OSError as e:
        sys.exit(f'打不开这个文件：{e}')

    m_flags = re.search(r'^_FLAGS\s*=\s*(\{.*\})\s*$', enc_text, flags=re.M)
    m_data = re.search(r"^_DATA\s*=\s*('.*'|\".*\")\s*$", enc_text, flags=re.M)
    if not m_flags or not m_data:
        parsed = _parse_envelope(enc_text)
        if parsed is None:
            sys.exit('这不是本工具生成的加密文件（找不到 _FLAGS / _DATA 或加密源码包标记）')
        meta, payload_b64 = parsed
        text = _decrypt_envelope(meta, payload_b64)
        source_name = os.path.basename((meta.get('SOURCE') or '').replace('\\', '/'))
        if not source_name:
            source_name = '恢复源码' + _default_extension_for_language(meta.get('LANGUAGE', ''))
        directory = os.path.dirname(os.path.abspath(enc_path))
        stem, extension = os.path.splitext(source_name)
        out_path = _unique_output_path(os.path.join(directory, stem), '_还原', extension)
        with open(out_path, 'w', encoding='utf-8', newline='') as f:
            f.write(text)
        print(f'已还原源码：{out_path}（语言：{meta.get("LANGUAGE", "未知")}）')
        return
    try:
        flags = ast.literal_eval(m_flags.group(1))
        b85 = ast.literal_eval(m_data.group(1))
    except (ValueError, SyntaxError):
        sys.exit('_FLAGS 或 _DATA 的内容被改动过，未能解析')

    data = base64.b85decode(b85)
    if flags.get('password'):
        data = _xor(data, _keystream(_ask_secret('密码：'), len(data)))
    if flags.get('zlib'):
        try:
            data = zlib.decompress(data)
        except zlib.error:
            sys.exit('密码错误或文件已损坏')

    base_noext = os.path.splitext(enc_path)[0]
    if flags.get('marshal'):
        try:
            code_obj = marshal.loads(data)
        except ValueError:
            sys.exit('密码错误，或加密时的 Python 版本和现在不一致')
        print('这个文件是“字节码混淆”方式加密的：能还原出字节码，但还原不出原始的源代码文字'
              '（注释、变量名格式等信息在编译成字节码时已经丢失），只能看反汇编结果。')
        out_path = base_noext + '_反汇编.txt'
        n = 1
        while os.path.exists(out_path):
            out_path = f'{base_noext}_反汇编_{n}.txt'
            n += 1
        buf = io.StringIO()
        dis.dis(code_obj, file=buf)
        with open(out_path, 'w', encoding='utf-8') as f:
            f.write(buf.getvalue())
        print(f'已生成反汇编文件：{out_path}\n如果需要能再次运行的文件，直接运行原来的加密文件即可，不需要解密。')
        return

    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        sys.exit('密码错误')
    out_path = base_noext + '_还原.py'
    n = 1
    while os.path.exists(out_path):
        out_path = f'{base_noext}_还原_{n}.py'
        n += 1
    with open(out_path, 'w', encoding='utf-8') as f:
        f.write(text)
    print(f'已还原源码：{out_path}')


print('''1. 变量改名（修复拼写错误）
2. 删除全部注释
3. 删除指定行的注释（单行/范围/多行/多个范围）
4. 替换全部注释内容（统一内容/逐行填表）
5. 替换指定行的注释内容（单行/范围/多行/多个范围）
6. 代码加密（Python 字节码方式；其他语言生成加密运行器或加密源码包）
7. 代码解密（还原本工具生成的 Python 加密文件和加密源码包）
8. 处理换行（删除/替换；指定行、范围、多行、多个范围）
9. 处理空格（删除/替换；指定行、范围、多行、多个范围）''')
choice = input('请选择(1-9)：').strip()
if choice == '1':
    rename()
elif choice in ('2', '3', '4', '5'):
    run_comments(choice)
elif choice == '6':
    encrypt_code()
elif choice == '7':
    decrypt_file()
elif choice == '8':
    run_whitespace('newline')
elif choice == '9':
    run_whitespace('space')
else:
    print('没有这个选项')
