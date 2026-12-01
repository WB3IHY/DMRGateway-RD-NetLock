"""Made-up dashboard files for the installer tests."""
HOST = '[General]\nCallsign=N0CALL\nId=1234567\n'


def net(num, name, address, extra=()):
    lines = ['[DMR Network %d]' % num, 'Enabled=1']
    if name:
        lines.append('Name=%s' % name)
    lines += ['Address=%s' % address, 'Port=62031', 'Id=123456700', 'Password="p%d #x"' % num, *extra]
    return '\n'.join(lines) + '\n\n'


# As the dashboard writes it: numbers in a row, no rules on added networks
DASH = ('[General]\nId=1234567\nRFTimeout=300\n\n[XLX Network]\nEnabled=0\nPassword=x\n\n'
        + net(1, 'BrandMeister', '3103.master.brandmeister.network',
              ['TGDynRewrite=2,90,4000,5000,9,999910', 'PassAllTG=1', 'PassAllTG=2', 'PassAllPC=1', 'PassAllPC=2'])
        + net(2, 'TGIF_Network', 'tgif.network')
        + net(3, 'Mnet', 'mnetdmr.com')
        + net(4, None, '10.0.0.9')
        + '[DMR Network 77]\nEnabled=0\nName=DMR2YSF\nAddress=127.0.0.2\nTGRewrite=2,7700001,2,1,99999\n\n'
        + '[GPSD]\nEnable=0\n')
