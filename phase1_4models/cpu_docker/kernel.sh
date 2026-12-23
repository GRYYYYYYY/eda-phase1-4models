#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
dst=$PWD
export PATH="$PWD/tools/host/usr/bin:$PATH"
export C_INCLUDE_PATH="$PWD/tools/host/usr/include:$PWD/tools/host/usr/include/x86_64-linux-gnu"
export LIBRARY_PATH="$PWD/tools/host/usr/lib/x86_64-linux-gnu"
cd "$(cat tools/kernel-workdir)"/linux-7.4
export ARCH=um SUBARCH=x86_64
if [ ! -e .config ]; then make defconfig;fi
for k in XFS_FS XFS_QUOTA XFS_POSIX_ACL QFMT_V2 SMP 64BIT UBD BLK_DEV_UBD BLK_DEV_LOOP INET IPV6 NET NET_NS VETH BRIDGE PACKET UNIX NETDEVICES DUMMY NETFILTER NETFILTER_ADVANCED BPF BPF_SYSCALL CGROUPS CGROUP_BPF CGROUP_PIDS CGROUP_SCHED FAIR_GROUP_SCHED CFS_BANDWIDTH CGROUP_CPUACCT CGROUP_DEVICE CGROUP_FREEZER CPUSETS MEMCG BLK_CGROUP CGROUP_PERF NAMESPACES USER_NS PID_NS UTS_NS IPC_NS TIME_NS POSIX_MQUEUE SYSVIPC SECCOMP SECCOMP_FILTER PROC_FS SYSFS DEVTMPFS DEVTMPFS_MOUNT TMPFS TMPFS_POSIX_ACL TMPFS_XATTR EXT4_FS EXT4_FS_SECURITY EXT4_FS_POSIX_ACL OVERLAY_FS FILE_LOCKING EVENTFD EPOLL SIGNALFD INOTIFY_USER TUN UNIX98_PTYS MULTIUSER POSIX_TIMERS FUTEX KALLSYMS KEYS BINFMT_ELF BINFMT_SCRIPT IKCONFIG IKCONFIG_PROC HIGH_RES_TIMERS; do scripts/config -e "$k";done
for k in IPV6_SIT IPV6_TUNNEL NET_IPIP DEBUG_INFO DEBUG_INFO_DWARF_TOOLCHAIN_DEFAULT DEBUG_KERNEL HOSTFS UML_NET UML_NET_DAEMON UML_NET_SLIP UML_NET_SLIRP UML_NET_TUNTAP UML_NET_VDE UML_NET_PCAP UML_NET_VECTOR UML_SOUND MODULES UML_X86_XSTATE UML_TIME_TRAVEL_SUPPORT; do scripts/config -d "$k";done
scripts/config -e DEBUG_INFO_NONE --set-val NR_CPUS 20 --set-val LOG_BUF_SHIFT 18
make olddefconfig
if [[ ! -e "$dst/evidence/uml.config" ]]; then
    cp .config "$dst/evidence/uml.config"
elif ! cmp -s .config "$dst/evidence/uml.config"; then
    config=$(mktemp "$dst/evidence/uml-rebuild.XXXXXXXX")
    cp .config "$config"
    echo "Changed kernel configuration recorded in $config"
fi
make -j28 linux
cp linux "$dst/tools/linux.new"
mv "$dst/tools/linux.new" "$dst/tools/linux"
