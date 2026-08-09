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

"""Run the add-on's tests.

    blender --background --factory-startup --python tests/run.py

Most tests build what they need in Blender and read the result back, so
they need nothing but Blender itself. Pass a folder of .pie files to also
run every one of them through an import and export and compare the two:

    blender --background --factory-startup --python tests/run.py -- \\
        --corpus path/to/models

Exits non-zero if any test fails.
"""

# Nothing in this folder may share a name with a module Blender imports at
# startup, because the folder goes on sys.path ahead of everything else.

import argparse
import os
import sys
import traceback

import bpy


def loadAddon():
    """Import the add-on, from a checkout if it is not installed."""
    try:
        import pie_addon
        return pie_addon
    except ImportError:
        pass

    import importlib.util

    addonDir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    spec = importlib.util.spec_from_file_location(
        'pie_addon', os.path.join(addonDir, '__init__.py'),
        submodule_search_locations=[addonDir]
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules['pie_addon'] = module
    spec.loader.exec_module(module)
    return module


def annotate(name, message):
    """Report a failure where a build will show it."""
    if not os.environ.get('GITHUB_ACTIONS'):
        return

    escaped = (message.replace('%', '%25')
                      .replace('\r', '%0D')
                      .replace('\n', '%0A'))
    print('::error title={n}::{m}'.format(n=name, m=escaped))


def summarise(rows):
    """Write a table where a build will show it."""
    path = os.environ.get('GITHUB_STEP_SUMMARY')

    if not path:
        return

    with open(path, 'a') as fh:
        fh.write('| Test | Result |\n|---|---|\n')

        for name, result in rows:
            fh.write('| {n} | {r} |\n'.format(n=name, r=result))


def main():
    argv = sys.argv[1:]

    if '--' in sys.argv:
        argv = sys.argv[sys.argv.index('--') + 1:]

    parser = argparse.ArgumentParser(prog='tests/run.py')
    parser.add_argument('--corpus', default=None,
                        help='folder of .pie files to round trip')
    parser.add_argument('--only', default=None,
                        help='run tests whose name contains this')
    args = parser.parse_args(argv)

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

    addon = loadAddon()
    addon.register()
    addon.exporter.verbose = False

    import cases

    cases.ADDON = addon
    cases.CORPUS = args.corpus

    tests = [(name, getattr(cases, name)) for name in sorted(dir(cases))
             if name.startswith('test_')]

    if args.only:
        tests = [t for t in tests if args.only in t[0]]

    failed = []
    skipped = []
    rows = []

    for name, test in tests:
        try:
            result = test()
        except cases.Skip as reason:
            skipped.append(name)
            rows.append((name, 'skipped, {r}'.format(r=reason)))
            print('SKIP  {n}  {r}'.format(n=name, r=reason))
            continue
        except Exception as err:                            # noqa: BLE001
            failed.append(name)
            rows.append((name, 'FAILED, {e}'.format(e=err)))
            annotate(name, str(err))
            print('FAIL  {n}'.format(n=name))
            for line in traceback.format_exc().rstrip().split('\n'):
                print('        ' + line)
            continue

        rows.append((name, result or 'ok'))
        print('ok    {n}{r}'.format(n=name,
                                    r='  ' + result if result else ''))

    summarise(rows)

    print('-' * 66)
    print('{t} test(s), {f} failed, {s} skipped'
          .format(t=len(tests), f=len(failed), s=len(skipped)))

    sys.stdout.flush()
    return 1 if failed else 0


if __name__ == '__main__':
    # bpy does not always return from a normal interpreter exit
    os._exit(main())
