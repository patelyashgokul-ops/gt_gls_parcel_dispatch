{
    'name': 'GLS Parcel Dispatch & Cancellation',
    'summary': 'Prepare multi-parcel GLS shipments with parcel-level operational control',
    'description': 'Prepare GLS parcels from outgoing deliveries and validate package coverage, '
                   'addresses and kilogram weights locally. Carrier requests are disabled in this version.',
    'version': '20.0.1.0.0',
    'author': 'Golok Technology',
    'support': 'patelyash.gokul@gmail.com',
    'category': 'Inventory/Delivery',
    'license': 'OPL-1',
    'price': 119.00,
    'currency': 'USD',
    'depends': ['stock_delivery'],
    'data': [
        'security/groups.xml',
        'security/ir.access.csv',
        'views/dispatch.xml',
        'views/integration.xml',
        'views/menus.xml',
    ],
    'application': True,
    'installable': True,
}
