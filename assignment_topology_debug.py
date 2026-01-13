#!/usr/bin/env python3
"""
assignment_topology_debug.py - Debug version to check iperf3 issues
"""

from mininet.topo import Topo
from mininet.net import Mininet
from mininet.node import OVSKernelSwitch, Host
from mininet.link import TCLink
from mininet.log import setLogLevel, info
from mininet.util import dumpNodeConnections
from mininet.cli import CLI
import time
import subprocess
import json
import os
import re
from datetime import datetime


# ============================================================
# Configuration - shorter test for debugging
# ============================================================
NUM_CLIENTS = 9
TEST_DURATION = 30       # Shorter for debugging
BANDWIDTH = 1
DELAY = '100ms'
QUEUE_SIZE = 100
LOSS = 0
BASE_PORT = 5201


class AssignmentTopology(Topo):
    def build(self):
        s1 = self.addSwitch('s1', cls=OVSKernelSwitch, failMode='standalone')
        s2 = self.addSwitch('s2', cls=OVSKernelSwitch, failMode='standalone')
        
        self.addLink(s1, s2, 
                     cls=TCLink,
                     bw=BANDWIDTH,
                     delay=DELAY,
                     loss=LOSS,
                     max_queue_size=QUEUE_SIZE,
                     use_htb=True)
        
        for i in range(1, NUM_CLIENTS + 1):
            host = self.addHost(f'h{i}', cls=Host, ip=f'10.0.0.{i}/24')
            self.addLink(host, s1, cls=TCLink, bw=100, delay='1ms', use_htb=True)
        
        server = self.addHost('h10', cls=Host, ip='10.0.0.10/24')
        self.addLink(server, s2, cls=TCLink, bw=100, delay='1ms', use_htb=True)


def get_tcp_algorithm():
    result = subprocess.run(['sysctl', 'net.ipv4.tcp_congestion_control'],
                          capture_output=True, text=True)
    return result.stdout.strip().split('=')[-1].strip()


def calculate_jains_fairness(throughputs):
    n = len(throughputs)
    if n == 0 or sum(throughputs) == 0:
        return 0.0
    sum_x = sum(throughputs)
    sum_x_squared = sum(x**2 for x in throughputs)
    return (sum_x ** 2) / (n * sum_x_squared)


def run_debug_test(net, duration=TEST_DURATION):
    """Debug version with detailed output"""
    server = net.get('h10')
    clients = [net.get(f'h{i}') for i in range(1, NUM_CLIENTS + 1)]
    
    results = {
        'algorithm': get_tcp_algorithm(),
        'duration': duration,
        'throughputs': [],
        'total_throughput': 0,
        'link_utilization': 0,
        'fairness_index': 0,
        'latencies': []
    }
    
    print(f"\n*** TCP Algorithm: {results['algorithm']}")
    print(f"*** Test Duration: {duration}s\n")
    
    # Use /tmp directly (shared filesystem in Mininet)
    result_dir = "/tmp/iperf_test"
    os.system(f'rm -rf {result_dir}')
    os.system(f'mkdir -p {result_dir}')
    
    # Kill existing iperf3
    os.system('sudo killall -9 iperf3 2>/dev/null')
    time.sleep(1)
    
    # Start servers - use one server with --one-off flag for each connection
    # Or use standard iperf3 with -s -1 (one-off mode)
    print("*** Starting iperf3 servers...")
    for i in range(NUM_CLIENTS):
        port = BASE_PORT + i
        # Use -1 for one-off mode (exit after single client)
        server.cmd(f'iperf3 -s -p {port} -1 &')
        print(f"    Port {port} ready")
    time.sleep(2)
    
    # Verify servers
    ps_output = server.cmd('ps aux | grep iperf3 | grep -v grep')
    print(f"\n*** Server processes:\n{ps_output}")
    
    # Start clients and wait for each one (foreground, not background)
    print("\n*** Starting iperf3 clients (foreground mode)...")
    
    # Start all clients in background but capture their output
    for i, client in enumerate(clients):
        port = BASE_PORT + i
        output_file = f'{result_dir}/client_{i+1}.json'
        
        # Run in background with output redirection
        cmd = f'iperf3 -c 10.0.0.10 -p {port} -t {duration} -J 2>&1 > {output_file} &'
        client.cmd(cmd)
        print(f"    h{i+1} -> 10.0.0.10:{port} started")
        time.sleep(0.2)
    
    # Wait for completion
    print(f"\n*** Waiting {duration + 10}s for test completion...")
    time.sleep(duration + 10)
    
    # Check if iperf3 clients finished
    for client in clients:
        client.cmd('wait')
    
    # Collect and DEBUG results
    print("\n*** Collecting results (DEBUG MODE)...")
    throughputs = []
    
    for i in range(NUM_CLIENTS):
        output_file = f'{result_dir}/client_{i+1}.json'
        
        # Check if file exists and read it
        file_check = os.path.exists(output_file)
        print(f"\n--- Client h{i+1} ---")
        print(f"    File exists: {file_check}")
        
        if file_check:
            with open(output_file, 'r') as f:
                content = f.read()
            
            # Print first 500 chars for debugging
            print(f"    File size: {len(content)} bytes")
            print(f"    Content preview: {content[:500]}...")
            
            # Try to parse JSON
            try:
                data = json.loads(content)
                if 'error' in data:
                    print(f"    ERROR: {data['error']}")
                    throughputs.append(0.0)
                elif 'end' in data:
                    if 'sum_sent' in data['end']:
                        bps = data['end']['sum_sent']['bits_per_second']
                        tp = bps / 1e6
                        print(f"    Throughput (sum_sent): {tp:.4f} Mbps")
                        throughputs.append(tp)
                    elif 'sum_received' in data['end']:
                        bps = data['end']['sum_received']['bits_per_second']
                        tp = bps / 1e6
                        print(f"    Throughput (sum_received): {tp:.4f} Mbps")
                        throughputs.append(tp)
                    else:
                        print(f"    No sum data found in 'end'")
                        print(f"    Available keys: {data['end'].keys()}")
                        throughputs.append(0.0)
                else:
                    print(f"    No 'end' key found")
                    print(f"    Available keys: {data.keys()}")
                    throughputs.append(0.0)
            except json.JSONDecodeError as e:
                print(f"    JSON parse error: {e}")
                throughputs.append(0.0)
        else:
            print(f"    File not found!")
            throughputs.append(0.0)
    
    # Calculate metrics
    results['throughputs'] = throughputs
    results['total_throughput'] = sum(throughputs)
    results['link_utilization'] = min((results['total_throughput'] / BANDWIDTH) * 100, 100.0)
    results['fairness_index'] = calculate_jains_fairness(throughputs)
    
    # Kill remaining iperf3
    os.system('sudo killall -9 iperf3 2>/dev/null')
    
    return results


def print_results(results):
    print("\n" + "=" * 60)
    print("              TEST RESULTS")
    print("=" * 60)
    
    print(f"\n[Configuration]")
    print(f"  TCP Algorithm:    {results['algorithm']}")
    print(f"  Test Duration:    {results['duration']} seconds")
    print(f"  Number of Flows:  {NUM_CLIENTS}")
    
    print(f"\n[Per-Flow Throughput (Mbps)]")
    for i, tp in enumerate(results['throughputs'], 1):
        bar = '█' * int(tp * 50) if tp > 0 else ''
        print(f"  h{i}: {tp:8.4f} Mbps {bar}")
    
    print(f"\n[Aggregate Metrics]")
    print(f"  Total Throughput:   {results['total_throughput']:.4f} Mbps")
    print(f"  Link Utilization:   {results['link_utilization']:.2f}%")
    print(f"  Jain's Fairness:    {results['fairness_index']:.4f}")
    print("=" * 60 + "\n")


def main():
    print("\n" + "=" * 60)
    print("    TCP Performance Test - DEBUG MODE")
    print("=" * 60 + "\n")
    
    # Clean up
    os.system('sudo mn -c 2>/dev/null')
    os.system('sudo killall -9 iperf3 2>/dev/null')
    time.sleep(1)
    
    topo = AssignmentTopology()
    net = Mininet(
        topo=topo,
        link=TCLink,
        autoSetMacs=True,
        autoStaticArp=True,
        controller=None
    )
    
    try:
        net.start()
        
        # Configure switches
        for switch in net.switches:
            switch.cmd(f'ovs-ofctl add-flow {switch.name} action=normal')
        time.sleep(2)
        
        dumpNodeConnections(net.hosts)
        
        # Quick connectivity test
        print("\n*** Quick connectivity test...")
        h1 = net.get('h1')
        h10 = net.get('h10')
        ping_result = h1.cmd('ping -c 3 10.0.0.10')
        print(ping_result)
        
        # Manual iperf3 test first
        print("\n*** Manual iperf3 test (single connection)...")
        h10.cmd('iperf3 -s -p 5201 -1 &')
        time.sleep(1)
        manual_result = h1.cmd('iperf3 -c 10.0.0.10 -p 5201 -t 5')
        print(manual_result)
        
        # Now run the full test
        print("\n*** Running full test...")
        results = run_debug_test(net, TEST_DURATION)
        print_results(results)
        
        # Optional: Drop into CLI for manual debugging
        # CLI(net)
        
    except Exception as e:
        print(f"\n*** Error: {e}")
        import traceback
        traceback.print_exc()
    finally:
        net.stop()
        os.system('sudo killall -9 iperf3 2>/dev/null')


if __name__ == '__main__':
    setLogLevel('info')
    main()
