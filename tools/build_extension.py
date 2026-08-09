#!/usr/bin/python3
# -*- coding: utf-8 -*- #

# ##### BEGIN GPL LICENSE BLOCK #####
#
#  This program is free software; you can redistribute it and/or
#  modify it under the terms of the GNU General Public License
#  as published by the Free Software Foundation; either version 2
#  of the License, or (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with this program; if not, write to the Free Software Foundation,
#  Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301, USA.
#
# ##### END GPL LICENSE BLOCK #####

"""Validate and package the add-on as a Blender extension.

    blender --background --factory-startup --python tools/build_extension.py

Blender does the packaging itself, through the same tool the Extensions
window uses, so what comes out is what it would produce. This checks the
result afterwards, since the manifest decides what goes in and a mistake
there is quiet: the archive still builds, it just carries the wrong files.

Exits non-zero if the manifest is rejected or the archive is not what it
should hold.
"""

# Nothing in this folder may share a name with a module Blender imports at
# startup, because the folder goes on sys.path ahead of everything else.

import argparse
import os
import subprocess
import sys
import zipfile

import bpy

# what an install needs, and what it has no use for
REQUIRED = ('blender_manifest.toml', '__init__.py', 'shared.py',
            'pie_import.py', 'pie_export.py', 'pie_material.py',
            'pie_model.py', 'COPYING.txt')
UNWANTED = ('docs/', 'tests/', '.git/', '.github/', 'dist/',
            '__pycache__/', 'TODO.txt')


def findExtensionTool():
    """Blender's own extension command, wherever this Blender keeps it."""
    path = os.path.join(bpy.utils.system_resource('SCRIPTS'), 'addons_core',
                        'bl_pkg', 'cli', 'blender_ext.py')

    return path if os.path.isfile(path) else None


def run(tool, *arguments):
    result = subprocess.run([sys.executable, tool] + list(arguments),
                            capture_output=True, text=True)

    output = (result.stdout + result.stderr).strip()

    if output:
        print(output)

    return result.returncode


def check(archive):
    """Make sure the archive holds what an install needs and no more."""
    with zipfile.ZipFile(archive) as package:
        names = package.namelist()

    problems = []

    for name in REQUIRED:
        if name not in names:
            problems.append('missing ' + name)

    for name in names:
        for unwanted in UNWANTED:
            if name.startswith(unwanted) or ('/' + unwanted) in name:
                problems.append('should not be packaged: ' + name)

    print('{n} file(s) in the archive'.format(n=len(names)))

    for name in sorted(names):
        print('  ' + name)

    return problems


def main():
    argv = sys.argv[1:]

    if '--' in sys.argv:
        argv = sys.argv[sys.argv.index('--') + 1:]

    parser = argparse.ArgumentParser(prog='tools/build_extension.py')
    parser.add_argument('--out', default='dist',
                        help='where to write the package')
    args = parser.parse_args(argv)

    source = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    output = os.path.abspath(args.out)
    tool = findExtensionTool()

    if tool is None:
        print('this Blender has no extension tooling, needs 4.2 or later',
              file=sys.stderr)
        return 1

    print('Blender {v}'.format(v=bpy.app.version_string))

    if run(tool, 'validate', source) != 0:
        print('the manifest was rejected', file=sys.stderr)
        return 1

    # the tool writes its temporary file beside the target
    os.makedirs(output, exist_ok=True)

    if run(tool, 'build', '--source-dir', source,
           '--output-dir', output) != 0:
        print('the package could not be built', file=sys.stderr)
        return 1

    archives = [os.path.join(output, n) for n in sorted(os.listdir(output))
                if n.endswith('.zip')]

    if not archives:
        print('nothing was built into ' + output, file=sys.stderr)
        return 1

    archive = archives[-1]
    problems = check(archive)

    for problem in problems:
        print('  PROBLEM  ' + problem, file=sys.stderr)

    print('{a}  {n} bytes'.format(a=archive, n=os.path.getsize(archive)))

    step = os.environ.get('GITHUB_OUTPUT')

    if step:
        with open(step, 'a') as fh:
            fh.write('archive={a}\n'.format(a=archive))
            fh.write('name={n}\n'.format(n=os.path.basename(archive)))

    return 1 if problems else 0


if __name__ == '__main__':
    # bpy does not always return from a normal interpreter exit
    os._exit(main())
