import ast
import base64
import dis
import getpass
import hashlib
import io
import keyword
import marshal
import os
import re
import shutil
import sys
import time
import tokenize
import zlib

path = sys.argv[1] if len(sys.argv) > 1 else input('请输入py文件路径：').strip().strip('"')
table = path + '.改名表.txt'

with open(path, encoding='utf-8-sig') as f:
    code = f.read()
    newline = f.newlines[0] if isinstance(f.newlines, tuple) else f.newlines  # 保留原换行符


def check():
    try:
        compile(code, path, 'exec')
        print('语法检查通过（注释掉的代码不检查）')
    except SyntaxError as e:
        print(f'语法错误：第 {e.lineno} 行，{e.msg}')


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


def rename():
    global code
    if not os.path.exists(table):
        # 第一次运行：列出代码里被赋值的变量名（含注释掉的代码）
        found = re.findall(r'^[ \t#]*([A-Za-z_]\w*)[ \t]*=(?!=)', code, flags=re.M)
        names = [n for n in dict.fromkeys(found) if not keyword.iskeyword(n)]
        with open(table, 'w', encoding='utf-8') as f:
            f.write(''.join(f'{n}=\n' for n in names))
        check()
        print(f'已生成 {table}\n在等号右边填新名字，不改的留空，然后再运行一次,如果不知道将文本发给ai,'
              f'说提示词:我的项目文件有拼写错误这是项目的变量列表请你将修改后不会出现拼写错误的变量名接在'
              f'=好后面格式原变量=修改后的变量(不加单引号和双引号)')
        return
    # 第二次运行：按表改名
    rules = {}
    with open(table, encoding='utf-8-sig') as f:
        for line in f:
            old, _, new = line.partition('=')
            old, new = old.strip(), new.strip()
            if old and new:
                if not new.isidentifier() or keyword.iskeyword(new):
                    sys.exit(f'新名字不合法：{new}')
                rules[old] = new
    if not rules:
        sys.exit('改名表里还没有填新名字')
    pattern = r'(?<![A-Za-z0-9_])(' + '|'.join(map(re.escape, rules)) + r')(?![A-Za-z0-9_])'
    code, count = re.subn(pattern, lambda m: rules[m.group(1)], code)
    print(f'替换了 {count} 处')
    save()


def find_comments():
    """返回 {行号: 起始列}。字符串里的 # 不算注释。"""
    result = {}
    try:
        for tok in tokenize.generate_tokens(io.StringIO(code).readline):
            if tok.type == tokenize.COMMENT:
                row, col = tok.start
                # 保留开头的运行声明和编码声明
                if row == 1 and tok.string.startswith('#!'):
                    continue
                if row <= 2 and re.match(r'#.*?coding[:=]', tok.string):
                    continue
                result[row] = col
    except (SyntaxError, tokenize.TokenError) as e:
        sys.exit(f'文件有语法错误，无法识别注释，请先修复：{e}')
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


def edit_comments(changes, comments):
    """changes: {行号: None 表示删除，字符串表示新内容}，一次性处理，行号不会错位"""
    global code
    lines = code.split('\n')
    output = []
    for row, line in enumerate(lines, 1):
        if row in changes:
            before = line[:comments[row]]
            text = changes[row]
            if text is None:
                line = before.rstrip()
                if not line:  # 整行都是注释，删掉这一行
                    continue
            else:
                line = before + ('# ' + text if text else '#')
        output.append(line)
    code = '\n'.join(output)
    if lines[-1] == '' and code and not code.endswith('\n'):
        code += '\n'


def replace_by_table(comments, selected=False):
    """第一次运行生成替换表，第二次运行按表替换；新内容留空的不改"""
    note_table = path + ('.指定行替换表.txt' if selected else '.注释替换表.txt')
    menu = '5' if selected else '4'
    lines = code.split('\n')
    old = {row: lines[row - 1][col:].rstrip() for row, col in comments.items()}
    if not os.path.exists(note_table):
        rows = comments.keys()
        if selected:
            rows = ask_lines('要替换哪些行的注释（例：3 或 5-10 或 3,8,12-15）：') & comments.keys()
            if not rows:
                print('所选行里没有注释，没有生成替换表')
                return
        with open(note_table, 'w', encoding='utf-8') as f:
            f.write(''.join(f'{row}|原={text}\n{row}|新=\n\n' for row, text in old.items() if row in rows))
        print(f'已生成 {note_table}\n在每个“新=”右边填新内容（不用写#），不改的留空，然后再运行一次，依次选 {menu}、2。')
        return
    origin, changes = {}, {}
    with open(note_table, encoding='utf-8-sig') as f:
        for line in f:
            m = re.match(r'(\d+)\|(原|新)=(.*)', line.rstrip('\n'))
            if not m:
                if line.strip():
                    sys.exit(f'替换表格式错误，文件未改动：{line.strip()}')
                continue
            row, kind, text = int(m[1]), m[2], m[3]
            if kind == '原':
                origin[row] = text.rstrip()
            elif text.strip():
                changes[row] = text.strip().lstrip('#').strip()
    if not changes:
        print('替换表里还没有填新内容，文件未改动')
        return
    stale = [row for row in changes if old.get(row) is None or old[row] != origin.get(row)]
    if stale:
        sys.exit(f'这些行和替换表对不上：{stale}\n代码可能改过了，请删除 {note_table} 后重新生成。文件未改动')
    if apply_changes(changes, comments):
        os.replace(note_table, note_table + '.bak')  # 用过的表改名，下次重新生成


def apply_changes(changes, comments):
    """预览并确认后执行，执行了返回 True"""
    print('将要处理：')
    lines = code.split('\n')
    for row in sorted(changes):
        new = '删除' if changes[row] is None else f'改为 # {changes[row]}'
        print(f'  第 {row} 行 {lines[row - 1][comments[row]:]}  ->  {new}')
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
        changes = dict.fromkeys(comments)
    elif choice == '3':  # 删除指定行
        rows = ask_lines('要删除哪些行的注释（例：3 或 5-10 或 3,8,12-15）：')
        changes = dict.fromkeys(sorted(rows & comments.keys()))
    elif choice == '4':  # 替换全部
        print('  1. 将所有注释改为同一个内容\n  2. 将每行注释改为特定内容（用替换表填写）')
        mode = input('请选择(1-2)：').strip()
        if mode == '2':
            replace_by_table(comments)
            return
        if mode != '1':
            print('没有这个选项')
            return
        changes = dict.fromkeys(comments, input('新的注释内容：').strip().lstrip('#').strip())
    else:  # 替换指定行
        print('  1. 按组输入内容\n  2. 将每行注释改为特定内容（用替换表填写）')
        mode = input('请选择(1-2)：').strip()
        if mode == '2':
            replace_by_table(comments, selected=True)
            return
        if mode != '1':
            print('没有这个选项')
            return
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
            text = input('这一组的新注释内容：').strip().lstrip('#').strip()
            changes.update(dict.fromkeys(sorted(rows & comments.keys()), text))
    if not changes:
        print('所选行里没有注释，文件未改动')
        return
    apply_changes(changes, comments)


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


_ENCRYPT_PROFILES = {
    '1': ('轻度混淆（仅 Base64，无密码，速度最快，最容易被还原）', dict(marshal=False, zlib=False, password=False)),
    '2': ('压缩混淆（zlib 压缩 + Base64，体积更小，源码仍可还原）', dict(marshal=False, zlib=True, password=False)),
    '3': ('字节码混淆（编译成字节码再加密，看不到源码，但要求运行环境的 Python 版本和加密时一致）',
          dict(marshal=True, zlib=False, password=False)),
    '4': ('密码加密（不编译字节码，只是加了密码锁，没有密码无法运行，源码本身强度一般）',
          dict(marshal=False, zlib=False, password=True)),
    '5': ('综合加密（字节码 + 压缩 + 密码，这几种里强度最高，同样要求 Python 版本一致）',
          dict(marshal=True, zlib=True, password=True)),
}


def encrypt_code():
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
        password = getpass.getpass('设置运行密码：').strip()
        if not password:
            sys.exit('密码不能为空')
        if getpass.getpass('再输入一次确认：').strip() != password:
            sys.exit('两次密码不一致，文件未生成')

    try:
        data = marshal.dumps(compile(code, path, 'exec')) if flags['marshal'] else code.encode('utf-8')
    except SyntaxError as e:
        sys.exit(f'文件有语法错误，无法编译成字节码：第 {e.lineno} 行，{e.msg}')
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
        sys.exit('这不是本工具生成的加密文件（找不到 _FLAGS / _DATA），无法解密')
    try:
        flags = ast.literal_eval(m_flags.group(1))
        b85 = ast.literal_eval(m_data.group(1))
    except (ValueError, SyntaxError):
        sys.exit('_FLAGS 或 _DATA 的内容被改动过，无法解析')

    data = base64.b85decode(b85)
    if flags.get('password'):
        data = _xor(data, _keystream(getpass.getpass('密码：'), len(data)))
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
6. 代码加密（多种方式，加密后仍可运行）
7. 代码解密（还原源码；字节码混淆方式只能还原反汇编结果）''')
choice = input('请选择(1-7)：').strip()
if choice == '1':
    rename()
elif choice in ('2', '3', '4', '5'):
    run_comments(choice)
elif choice == '6':
    encrypt_code()
elif choice == '7':
    decrypt_file()
else:
    print('没有这个选项')
