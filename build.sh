#!/bin/bash
echo "Building Frontend..."
cd frontend
npm install
npm run build
cd ..
echo "Build complete."
