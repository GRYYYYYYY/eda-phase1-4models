mkdir -p /out/trials
export PYTHONPATH=/repo/phase1_4models:/repo/phase1_4models/atlas/adapters:/inputs/packages
cd /repo/phase1_4models
python3.12 -u - <<'PY'
import core,platform_check
core.verify()
print('PLATFORM',platform_check.platform_id(),'PRIVATE_PROC',platform_check.private_proc())
PY
if grep -qw mode=bridge /proc/cmdline;then
 if [ -b /dev/vde ]; then
   mkdir -p /previous
   mount -o ro,noload -t ext4 /dev/vde /previous
   test -L raw/calibration
   ln -sfn /previous/trials raw/calibration
   python3.12 -u -c 'from platform_check import calibration_ok; print("GCD_RECHECK",calibration_ok())'
 fi
 mkdir -p /usr/python; mount --bind /inputs/python /usr/python
 ln -s ../python/bin/python3.12 /usr/bin/python3
 python3.12 -u /network.py
 if [ -f ./metadata_guest.py ]; then
   python3.12 -u ./metadata_guest.py
 elif [ -f ./loopback_test.py ]; then
   python3.12 -u ./loopback_test.py
 else
   cd /tmp
   python3.12 -u /relay_test.py
 fi
fi
if grep -qw mode=gcd /proc/cmdline;then
 python3.12 -u calibrate.py --design gcd
 python3.12 -u /image_record.py
 echo CALIBRATION_ACCEPTED
fi
