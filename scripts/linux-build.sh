#!/bin/bash

version=$(sed -n 's/.*"\([^"]*\)".*/\1/p' sbbtracker/version.py | head -n1)
rm -rf ./dist
. venv/bin/activate
cd sbbtracker/SBBBattleSim
pip install --no-deps ./rust/python
cd ../../
pyinstaller SBBTracker.spec
cp -r dist/SBBTracker/. release/linux/bin
cp -r assets release/linux/
cp -r cards release/linux/
cd release/
tar -zcvf "SBBTracker-v${version}.tar.gz" linux/ --transform s/linux/SBBTracker-v${version}/
cd ..
deactivate