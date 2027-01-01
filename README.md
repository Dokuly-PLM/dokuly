# Dokuly PLM System

Dokuly is an open-source Product Lifecycle Management system.
Built to be easy to use and maintain for teams that move fast.

This is a tool for designing and managing products and systems of all sizes.

dokuly is free to use and simple to set up. See the [getting started guide](https://github.com/Dokuly-PLM/dokuly/blob/master/getting_started.md)

Some documentation can be found on [github pages](https://dokuly-plm.github.io/dokuly/)

<img width="1500" height="1500" alt="image" src="https://github.com/user-attachments/assets/ecbc22cf-a21c-4a01-a382-2347c2e6ef58" />

## Features

-  Product Data
  - Part numbering
  - BOM management
  - Revision control
  - Alternate parts
  - Issues
  - Change history with BOM comparison
  - Release management
  - Part-related files and documentation
  - Vendor pricing with price breaks and currency conversion
  - Inventory
  - DigiKey API integration for part search and automatic data import ([Setup Guide](docs/admin/digikey_setup.md))
  - Nexar API integration for part search and automatic data import
- Documents
  - Document numbering
  - Automatic front page generation
  - Built-in viewer
  - Custom document types, width document number prefixes
  - Issues
- Projects
  - Relate parts and documents to projects
  - Project-based access control
- Requirements
  - Track requirements in a model-based environment
  - Derived, hierarchical, and superseding relations
- API
  - Support for multiple API keys
  - Project-based access control per API key
  - API-key expiry date

## Contribution

Dokuly was originally developed as an internal tool by [Erik Buer](https://www.linkedin.com/in/erik-buer/) and [Erik Hole](https://www.linkedin.com/in/erik-hole-b7b40196/) and has since been released as an open-source project.
The project relies on your contributions to stay updated with the latest features.

Please submit issues and feature requests. This helps us see the users' needs, and make a smooth experience.
Bug fixes and PRs are highly appreciated.

## Django 6 upgrade

The backend now uses Python 3.12 and Django 6.1.4. `django-cryptography` has been replaced with `django-encrypted-model-fields`; migration `0064_encrypted_fields_django6` converts the existing encrypted organization fields while preserving their values.

Verification covered fresh and legacy-data PostgreSQL migrations, forward and reverse encryption conversion, Django system and migration checks, 17 app tests, and the Docker build.

If `FIELD_ENCRYPTION_KEY` is not set, a stable fallback is derived from `SECRET_KEY`. Configure a dedicated `FIELD_ENCRYPTION_KEY` for production.
